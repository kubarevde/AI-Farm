import json
import os
import sqlite3
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from unittest.mock import patch

from academy import providers
from academy.core import Academy, Problem, SCHEMA
from academy.curriculum import LESSONS, assignment, exercise, solve
from academy.learning import metrics
from academy.management import manage

DAY=datetime(2026,11,30,5,tzinfo=timezone.utc)


class Learning(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{"ACADEMY_PROVIDERS":"{}","ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_TZ":"UTC"},clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.restart()

    def restart(self):
        self.a=Academy(self.tmp.name,clock=lambda:DAY.replace(hour=12))
        self.a.recover()

    def session(self,mode="practice",role="planner",model="simulator",**kwargs):
        req=dict(id=str(uuid.uuid4()),mode=mode,role=role,model=model)
        req.update(kwargs)
        key=self.a.run(req)["id"]
        return self.a.run_detail(key)

    def qualify(self,model="simulator"):
        self.session(model=model)
        skill=self.a.info()["skills"][0]
        with self.assertRaises(Problem):
            manage(self.a,"activate",dict(id=skill["id"]))
        self.session("exam",model=model)
        self.assertFalse(self.a.info()["skills"][0]["active"])
        manage(self.a,"activate",dict(id=skill["id"]))
        return skill["id"]

    def note(self,scope,owner,body,**extra):
        manage(self.a,"memory",dict(scope=scope,owner=owner,body=body,origin="Локальный протокол 1",category="method",**extra))
        return self.a.info()["memory"][0]["id"]

    def approve(self,id,verdict="verified"):
        manage(self.a,"review",dict(id=id,verdict=verdict,evidence="Сверено с протоколом 1"))

    def test_scope_verification_revision_persistence(self):
        private=self.note("individual","planner","Индивидуальный вывод")
        shared=self.note("collective","","Коллективный вывод")
        project=self.note("project","А","Вывод проекта А")
        rejected=self.note("collective","","Ошибочный вывод")
        self.assertFalse(self.session("baseline")["context"])
        self.approve(shared)
        self.approve(project)
        self.approve(rejected,"rejected")
        self.approve(private)
        pending=self.note("collective","","Уточнение",previous=shared)
        self.restart()
        first=self.session(role="developer",project="А")["context"]
        self.assertEqual(set(first),{shared,project})
        self.approve(pending)
        second=self.session(project="Б")["context"]
        self.assertIn(private,second)
        self.assertIn(pending,second)
        self.assertFalse({project,shared,rejected}&set(second))

    def test_skill_approval_rollback_and_prompt(self):
        first=self.qualify()
        second=manage(self.a,"revise_skill",{"id":first,"method":"Сначала сверить все зависимости, затем приоритет."})["result"]
        self.session("exam",skill_id=second)
        manage(self.a,"activate",dict(id=second))
        self.assertNotEqual(first,second)
        manage(self.a,"activate",{"id":first})
        self.restart()
        self.assertEqual(self.session()["skill_id"],first)
        manage(self.a,"revise_skill",{"id":first,"method":"Новая методика"})
        alternative=self.a.info()["skills"][0]
        self.assertFalse(alternative["verified_run"])
        self.assertFalse(alternative["active"])
        self.assertEqual(self.session("exam",skill_id=alternative["id"])["skill_id"],alternative["id"])

    def test_controlled_difference_and_holdout(self):
        def fake(job):
            truth=solve(job["role"],job["data"])
            prior=json.loads(job["messages"][1]["content"])["prior_method"]
            if job["data"]["records"][0]["id"].startswith("K-") and not prior:
                truth=truth[1:]
            return {"answer":{"ids":truth,"method":"Проверить ограничения."},"usage":0}
        with patch("academy.providers.invoke",side_effect=fake):
            before=self.session("baseline")
            self.assertEqual(before["status"],"failed")
            with self.assertRaises(Problem):
                self.session("followup",baseline=before["id"])
            self.qualify()
            after=self.session("followup",baseline=before["id"])
            self.assertEqual(after["payload"],before["payload"])
            self.assertEqual(after["status"],"passed")
            self.assertEqual(before["context"],[])
            self.assertLess(before["metrics"]["quality"],after["metrics"]["quality"])
            self.assertEqual(before["metrics"]["corrections"],1)
            self.assertEqual(after["metrics"]["requirements"],3)
            with self.assertRaises(Problem):
                self.session("followup",baseline=before["id"])
        with self.a.connect() as db:
            for mode,raw in db.execute("SELECT mode,payload FROM runs WHERE mode IN ('practice','exam')"):
                self.assertTrue(all(r["id"].startswith("R-" if mode=="practice" else "K-") for r in json.loads(raw)["records"]))
        self.restart()
        self.assertEqual(self.a.info()["comparisons"][0]["followup"],after["id"])
        self.assertEqual(self.a.info()["comparisons"][0]["verdict"],"improved")

    def test_failed_practice_repeat_after_fix(self):
        with patch("academy.providers.invoke",return_value={"answer":{"ids":[]},"usage":0}):
            failed=self.session()
        self.assertEqual(failed["status"],"failed")
        self.assertFalse(self.a.info()["skills"])
        with patch("academy.providers.invoke",wraps=providers.invoke) as invoke:
            fixed=self.session(retry_of=failed["id"])
            self.assertEqual(json.loads(invoke.call_args.args[0]["messages"][1]["content"])["correction"],failed["note"])
        self.assertEqual(fixed["status"],"passed")
        self.assertEqual(fixed["payload"],failed["payload"])
        self.assertEqual(fixed["retry_of"],failed["id"])

    def test_programs_and_rubric(self):
        manage(self.a,"program",dict(role="architect",goal="Соблюдать ограничение выборки",level=3))
        self.restart()
        r=self.session(role="architect")
        self.assertEqual(r["level"],3)
        self.assertEqual(r["payload"]["max_results"],3)
        self.assertIn("архивные",r["assignment"])
        self.assertEqual(len(LESSONS),12)
        self.assertEqual(metrics(["a","b"],{"ids":["b","a"]},.1,False)["requirements"],2)
        for role in LESSONS:
            self.assertGreater(len(exercise(role,True,7,3)["records"]),len(exercise(role,False,7,1)["records"]))
        rows={"records":[{"id":"x","latency_ms":80,"compatible":True},{"id":"y","latency_ms":81,"compatible":True},
                         {"id":"z","latency_ms":20,"compatible":True,"archived":True}]}
        self.assertEqual(solve("architect",rows),["x"])

    def local_api(self,response,**limits):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                response(self)
            def log_message(self,*args): pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["ACADEMY_PROVIDERS"]=json.dumps({"local":dict(url=f"http://127.0.0.1:{server.server_port}/v1",model="test",**limits)})
        self.restart()

    def test_rate_limit_cooldown_survives_restart(self):
        calls=[]
        def response(h):
            calls.append(1)
            h.send_response(429)
            h.send_header("Retry-After","120")
            h.end_headers()
        self.local_api(response)
        row=self.session(model="local")
        self.assertEqual(row["status"],"error")
        self.assertEqual(row["metering"],"reserve")
        self.restart()
        with self.assertRaises(Problem) as ctx:
            self.session(model="local")
        self.assertEqual(ctx.exception.status,429)
        self.assertEqual(len(calls),1)

    def test_stop_active_process_and_persist(self):
        started,release=threading.Event(),threading.Event()
        def response(h):
            started.set()
            release.wait(6)
        self.local_api(response)
        with ThreadPoolExecutor(1) as executor:
            future=executor.submit(self.session,model="local")
            try:
                self.assertTrue(started.wait(3))
                with self.assertRaises(Problem):
                    self.session()
                manage(self.a,"pause",{})
                self.assertEqual(future.result(timeout=2)["status"],"stopped")
                self.restart()
                with self.assertRaises(Problem):
                    self.session()
                manage(self.a,"resume",{})
                self.assertEqual(self.session()["status"],"passed")
            finally:
                release.set()

    def test_timeout_and_unapproved_remote(self):
        release=threading.Event()
        self.local_api(lambda h:release.wait(4),timeout=1)
        try:
            result=self.session(model="local")
            self.assertEqual(result["status"],"error")
            self.assertIn("времени",result["note"])
        finally:
            release.set()
        os.environ["ACADEMY_PROVIDERS"]=json.dumps({"remote":{"url":"https://unused.invalid/v1","model":"test"}})
        self.restart()
        with patch("academy.providers.invoke") as send,self.assertRaises(Problem) as ctx:
            self.session(model="remote")
        self.assertEqual(ctx.exception.status,403)
        send.assert_not_called()

    def test_provider_limits_do_not_block_other_api(self):
        os.environ["ACADEMY_PROVIDERS"]=json.dumps({k:dict(url="http://127.0.0.1:1",model=k,daily=d) for k,d in (("limited",1),("available",10000))})
        self.restart()
        with patch("academy.providers.invoke",return_value={"answer":{"ids":[]},"usage":20}) as fake:
            with self.assertRaises(Problem): self.session(model="limited")
            self.session(model="available")
            self.assertEqual(fake.call_count,1)
        self.assertEqual(self.a.info()["limits"]["available"]["used"],20)

    def test_schema_migrates_old_data_twice(self):
        with TemporaryDirectory() as folder:
            path=folder+"/academy.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                args=("old","planner","practice","simulator","simulator","Имитатор","2026-11-27",DAY.isoformat(),"running",0,"simulated",json.dumps(exercise("planner",False,1)))
                db.execute("INSERT INTO runs(id,role,mode,model,source,label,day,started,status,units,metering,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",args)
            for _ in range(2):
                a=Academy(folder)
                a.recover()
                self.assertEqual(a.run_detail("old")["status"],"interrupted")
                with a.connect() as db:
                    self.assertEqual(db.execute("pragma integrity_check").fetchone()[0],"ok")
                    self.assertEqual(db.execute("pragma foreign_key_check").fetchall(),[])
