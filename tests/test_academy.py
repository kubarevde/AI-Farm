import json
import os
import threading
import unittest
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from tempfile import TemporaryDirectory
from unittest.mock import patch

from academy.core import Academy, Problem
from academy.management import manage
from academy.curriculum import LESSONS, exercise, grade, solve

DAY = datetime(2026,11,27,6,tzinfo=timezone.utc)


class AcademyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ACADEMY_TZ":"Asia/Novosibirsk","ACADEMY_API_URL":"http://127.0.0.1:1/v1","ACADEMY_MODEL":"test","ACADEMY_DAILY_TOKENS":"16000"}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        self.a = Academy(tmp.name,clock=lambda: DAY)

    def req(self, mode="practice", role="planner", model="simulator"):
        return dict(id=str(uuid.uuid4()),role=role,mode=mode,model=model)

    def test_full_cycle_for_registered_roles(self):
        for role in LESSONS:
            for mode in ["practice","exam","practice"]:
                key = self.a.run(self.req(mode,role))
                self.assertEqual(key["status"],"passed")
                if mode=="exam":
                    manage(self.a,"activate",{"id":self.a.info()["skills"][0]["id"]})
            self.assertEqual(self.a.run_detail(key["id"])["skill_used"],1)
        self.assertEqual(len(self.a.info()["skills"]),len(LESSONS))
        self.assertEqual(self.a.info()["budget"]["used"],0)

    def test_grader_negative_cases(self):
        data = exercise("developer",True,1)
        expected = solve("developer",data)
        self.assertEqual(len(expected),5)
        for ids in (expected[::-1],expected+expected,[],42):
            self.assertFalse(grade(expected,{"ids":ids})[0])

    def test_idempotency_and_exam_requires_draft(self):
        with self.assertRaises(Problem):
            self.a.run(self.req("exam"))
        req = self.req()
        self.assertEqual(self.a.run(req),self.a.run(req))
        self.assertEqual(len(self.a.info()["runs"]),1)

    def test_interrupted_reservation(self):
        def crash(job):
            with self.assertRaises(Problem):
                self.a.run(self.req())
            raise KeyboardInterrupt()
        with patch("academy.providers.invoke",crash), self.assertRaises(KeyboardInterrupt):
            self.a.run(self.req(model="api"))
        before = self.a.info()["budget"]["used"]
        self.a.recover()
        self.assertGreater(before,0)
        self.assertEqual(before,self.a.info()["budget"]["used"])
        self.assertEqual(self.a.info()["runs"][0]["status"],"interrupted")
        self.assertEqual(self.a.run(self.req())["status"],"passed")

    def test_budget_and_night_stop_before_send(self):
        with patch("academy.providers.invoke") as send:
            self.a.daily=10
            with self.assertRaises(Problem):
                self.a.run(self.req(model="api"))
            self.a.daily=16000
            self.a.clock=lambda: DAY.replace(hour=21)
            with self.assertRaises(Problem):
                self.a.run(self.req(model="api"))
            send.assert_not_called()

    def test_adapter_usage_memory_and_bad_answer(self):
        prompts = []
        class LocalModel(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != "/v1/chat/completions":
                    return self.send_error(404)
                packet = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                message = json.loads(packet["messages"][1]["content"])
                prompts.append(message["prior_method"])
                result = {"ids":solve("planner",message["input"]),"method":"Проверить зависимости и отсортировать по приоритету."}
                if len(prompts)==3:
                    result["method"] += " Проверить порядок повторно."
                if len(prompts)==4:
                    result["ids"]=[]
                body = json.dumps({"choices":[{"message":{"content":json.dumps(result)}}],"usage":{"total_tokens":100}}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*args):
                pass
        with HTTPServer(("127.0.0.1",0),LocalModel) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ,{"ACADEMY_API_URL":f"http://127.0.0.1:{server.server_port}/v1"}):
                    self.a=Academy(self.a.path.parent,clock=lambda:DAY)
                    for mode in ["practice","exam","practice","exam"]:
                        result=self.a.run(self.req(mode,model="api"))
                        if mode=="exam" and result["status"]=="passed":
                            manage(self.a,"activate",{"id":self.a.info()["skills"][0]["id"]})
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(result["status"],"failed")
        self.assertIsNone(prompts[0])
        self.assertTrue(prompts[1] and prompts[1]==prompts[2])
        state=self.a.info()
        self.assertEqual(state["budget"]["used"],400)
        self.assertIsNone(state["skills"][0]["verified_run"])
        self.assertTrue(state["skills"][1]["verified_run"])

    def test_provider_error_is_persisted(self):
        req=self.req(model="api")
        self.assertEqual(self.a.run(req)["status"],"error")
        row=self.a.run_detail(req["id"])
        self.assertGreater(row["units"],0)
        self.assertEqual(row["metering"],"reserve")


if __name__ == "__main__":
    unittest.main()
