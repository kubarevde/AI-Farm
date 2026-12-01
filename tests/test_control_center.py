from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from academy import api_manager, control_center as center, engine, factory, router, trials
from academy.core import Academy, Problem
from academy.curriculum import solve
from academy.management import manage
from provider_fixture import Fixture, fixtures

KEY = "control-center-synthetic-secret"
HOST = "models.academy-centre.example"


class ControlCenterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"ACADEMY_API_URL": "", "ACADEMY_MODEL": "",
            "ACADEMY_PROVIDERS": "{}", "ACADEMY_SECRETS_DIR": str(self.root / "vault")}))
        self.at = datetime(2026, 12, 1, 5, tzinfo=timezone.utc)
        self.a = Academy(self.root / "data", clock=lambda:self.at)

    @contextmanager
    def configured(self, token=False):
        first, second = Fixture(KEY), Fixture(KEY)
        first.models, second.models = first.models[:2], second.models[2:4]
        metered = {"billing":"token","daily_usd_micro":100000,"monthly_usd_micro":100000} if token else {}
        profile = {"catalog_allowed":True,"use_allowed":True,"terms":"Локальные синтетические данные",
                   "scenarios":["academy"],"billing":"subscription","daily_tokens":100000,"monthly_tokens":1000000} | metered
        with fixtures({HOST:first,"alternate.academy-centre.example":second}):
            self.providers, self.models = [], []
            for host in (HOST,"alternate.academy-centre.example"):
                pid = api_manager.save(self.a, {"label":host,"url":f"https://{host}/v1","key":KEY,"settings":profile})["id"]
                self.providers.append(pid)
                api_manager.refresh(self.a,{"id":pid})
                for n, item in enumerate(api_manager.catalog(self.a,pid)["models"], len(self.models)):
                    alias = item["id"]
                    override = {"cost_rank":n}
                    if token:
                        override |= {"input_usd_micro_per_million":1000000,"output_usd_micro_per_million":1000000}
                    api_manager.model_edit(self.a,{"id":pid,"model":alias,"metadata":override})
                    api_manager.models_edit(self.a,{"id":pid,"models":[alias],"allowed":True})
                    self.models.append(alias)
            yield first, second

    def start(self, **kw):
        plan = center.plan(self.a, {"direction":"documents","goal":"Проверять и редактировать документы",
            "roles":["clerk"],"project":"Синтетический проект","research":True,"synthetic":True,
            "max_calls":12,"max_micro":0} | kw)
        return center.control(self.a, {"id":plan["id"],"action":"start","confirmed":True})["id"]

    def prepare(self, key):
        data = center.prepare(self.a,{"id":key})
        return next(a for unit in data["units"] for a in unit["attempts"] if a["state"]=="awaiting")

    def send(self, key, attempt):
        return center.send(self.a,{"id":key,"attempt":attempt["id"],"confirmed":True})

    def test_complete_portable_skill_with_restart_and_closed_heldout_data(self):
        with self.configured() as (first, second):
            def reply(prompt):
                data = prompt["input"]
                ids = solve("clerk",data)
                if data["records"][0]["id"].startswith("K-") and prompt["model_role"]=="student" and not prompt["prior_method"]:
                    ids = ["deliberate-baseline-error"]
                return {"ids":ids,"method":"Пересчитать кратности строк, затем проверить подпись и оба порога."}
            first.reply=second.reply=reply
            draft = manage(self.a,"tool_draft",{"need":"Сравнение учебных версий"})["result"]
            manage(self.a,"tool_check",{"id":draft})
            manage(self.a,"tool_approve",{"id":draft})
            key = self.start(use_tool=True)
            sent=[]
            for stage in ("baseline","teach","practice","exam","qualify","blind"):
                attempt=self.prepare(key)
                self.assertEqual(attempt["stage"],stage)
                sent.append(attempt)
                self.send(key,attempt)
                if stage=="practice":
                    self.a=Academy(self.root/"data",clock=lambda:self.at)
                    self.a.recover()
            self.assertEqual([a["model"] for a in sent],
                             [self.models[i] for i in (0,1,0,0,0,2)])
            self.assertEqual(center.view(self.a,key)["units"][0]["comparison"],"improved")
            with self.assertRaises(Problem):
                center.control(self.a,{"id":key,"action":"approve","confirmed":True})
            center.control(self.a,{"id":key,"action":"tool","confirmed":True})
            result=center.control(self.a,{"id":key,"action":"approve","confirmed":True})
            skill=result["units"][0]["skill"]
            api_manager.models_edit(self.a,{"id":self.providers[0],"models":[self.models[0]],"allowed":False})
            transfer=self.prepare(key)
            self.assertEqual(transfer["model"],self.models[1])
            finished=self.send(key,transfer)
            self.assertEqual((finished["state"],finished["progressed"],finished["total"]),("done",8,8))
            self.assertEqual(finished["units"][0]["competence"],"confirmed")
            prompts=[json.loads(r[3]["messages"][-1]["content"]) for r in first.requests if r[0]=="POST"]
            self.assertEqual(prompts[0]["input"],prompts[3]["input"])
            self.assertNotEqual(prompts[3]["input"],prompts[4]["input"])
            self.assertIsNone(prompts[1]["prior_method"])
            self.assertIsNotNone(prompts[-1]["prior_method"])
            self.assertIn("tool_observations",prompts[-1]["input"])
            self.assertEqual(prompts[0]["verified_memory"],[])
            review=json.loads(second.requests[-1][3]["messages"][-1]["content"])
            self.assertIsNone(review["prior_method"])
            self.assertNotEqual(review["input"],prompts[4]["input"])
            with closing(self.a.connect()) as db:
                self.assertEqual(db.execute("SELECT active FROM skills WHERE id=?",(skill,)).fetchone()[0],0)
                self.assertEqual(db.execute("SELECT skill_id,tool_version FROM runs WHERE id=?",(transfer["id"],)).fetchone()[:],(skill,draft))
                self.assertEqual(list(engine.export_examples(db,"lora")),[])
                self.assertEqual(db.execute("SELECT count(*) FROM memory").fetchone()[0],0)
                with self.assertRaises(Problem):
                    trials.select_skill(db,"clerk","revision",skill)
            with self.assertRaises(Problem):
                manage(self.a,"activate",{"id":skill})
            for a in sent:
                details=self.a.run_detail(a["id"])
                self.assertEqual((details["payload"],details["answer"],details["expected"]),({},None,None))
            self.assertNotIn(KEY,json.dumps(finished))
            self.assertNotIn("K-",json.dumps(finished))
            self.assertEqual(self.send(key,transfer)["usage"]["calls"],7)

    def test_research_policy_versioning_manual_confirmation_and_deadline(self):
        with self.configured():
            key=self.start(research=False)
            with self.assertRaisesRegex(Problem,"Нет допустимой модели"):
                self.prepare(key)
            with self.assertRaisesRegex(Problem,"подтверждения"):
                center.plan(self.a,{"goal":"Тест","automation":"scheduled"})
            center.control(self.a,{"id":key,"action":"stop"})
            draft=center.plan(self.a,{"goal":"Новая версия","roles":["clerk","security"],"previous":key,
                                "research":True,"synthetic":True,"max_seconds":60})
            self.assertEqual((draft["family"],draft["version"],len(draft["units"])),(key,2,2))
            with self.assertRaises(Problem):
                center.control(self.a,{"id":draft["id"],"action":"start"})
            center.control(self.a,{"id":draft["id"],"action":"start","confirmed":True})
            item=self.prepare(draft["id"])
            with self.assertRaises(Problem):
                center.send(self.a,{"id":draft["id"],"attempt":item["id"],"confirmed":False})
            with self.assertRaises(Problem):
                self.a.run({"id":item["id"],"mode":"cycle","role":"clerk","model":item["model"]})
            self.at+=timedelta(seconds=61)
            with self.assertRaisesRegex(Problem,"истёк"):
                self.send(draft["id"],item)
            self.assertEqual(center.view(self.a,draft["id"])["state"],"expired")

    def test_project_and_session_caps_apply_at_final_reserve(self):
        with self.configured(token=True) as (first,_):
            key=self.start(max_micro=100000)
            attempt=self.prepare(key)
            self.assertGreater(attempt["cost"],0)
            center.project_cap(self.a,{"project":"Синтетический проект","monthly_micro":attempt["cost"]-1})
            with self.assertRaisesRegex(Problem,"месячный бюджет проекта"):
                self.send(key,attempt)
            self.assertEqual(center.view(self.a,key)["usage"]["calls"],0)
            center.project_cap(self.a,{"project":"Синтетический проект","monthly_micro":attempt["cost"]})
            self.send(key,attempt)
            second=self.prepare(key)
            with self.assertRaisesRegex(Problem,"месячный бюджет проекта"):
                self.send(key,second)
            self.assertEqual(sum(r[0]=="POST" for r in first.requests),1)
            key2=self.start(max_micro=1)
            with self.assertRaisesRegex(Problem,"предел учебной сессии"):
                self.prepare(key2)

    def test_stop_active_reserve_and_duplicate_send(self):
        with self.configured() as (first,_):
            key=self.start()
            item=self.prepare(key)
            entered,release=threading.Event(),threading.Event()
            def wait():
                entered.set()
                if not release.wait(5):
                    raise AssertionError("fixture remained blocked")
            first.hold=wait
            with ThreadPoolExecutor(max_workers=2) as pool:
                call=pool.submit(self.send,key,item)
                try:
                    self.assertTrue(entered.wait(3))
                    self.send(key,item)
                    center.network(self.a,{"paused":True})
                    self.assertTrue(center.view(self.a)["network_paused"])
                    with self.assertRaisesRegex(Problem,"остановлены"):
                        api_manager.refresh(self.a,{"id":self.providers[1]})
                    center.network(self.a,{"paused":False})
                finally:
                    release.set()
                result=call.result()
            self.assertEqual((result["state"],result["usage"]["calls"],result["usage"]["uncertain"]),("unknown",1,1))
            self.assertEqual(sum(r[0]=="POST" for r in first.requests),1)
            with self.assertRaises(Problem):
                self.prepare(key)

    def test_restart_discards_preview_and_preserves_unknown_attempt(self):
        with self.configured():
            key=self.start()
            stale=self.prepare(key)
            self.a=Academy(self.root/"data",clock=lambda:self.at)
            self.a.recover()
            with self.assertRaises(Problem):
                self.send(key,stale)
            live=self.prepare(key)
            from academy import providers
            def crash(_):
                raise KeyboardInterrupt
            with patch.object(providers,"invoke",side_effect=crash):
                with self.assertRaises(KeyboardInterrupt):
                    self.send(key,live)
            self.a=Academy(self.root/"data",clock=lambda:self.at)
            self.a.recover()
            recovered=center.view(self.a,key)
            self.assertEqual(recovered["state"],"unknown")
            self.assertEqual(recovered["usage"]["calls"],1)
            self.assertGreater(recovered["usage"]["tokens"],0)
            self.assertEqual(recovered["units"][0]["attempts"][-1]["state"],"unknown")
            with self.assertRaises(Problem):
                self.prepare(key)

    def test_deterioration_and_max_attempts(self):
        with self.configured() as (first,_):
            key=self.start(max_iterations=1)
            for _ in range(3):
                self.send(key,self.prepare(key))
            first.reply=lambda payload: {"ids":["wrong"],"method":"Проверить поля"}
            result=self.send(key,self.prepare(key))
            self.assertEqual(result["units"][0]["comparison"],"declined")
            self.assertEqual(result["units"][0]["phase"],"qualify")
            exhausted=self.send(key,self.prepare(key))
            self.assertEqual(exhausted["state"],"failed")
            with self.assertRaises(Problem):
                self.prepare(key)

    def test_external_gate_kills_real_worker_waiting_on_loopback(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        entered, release = threading.Event(), threading.Event()

        class SlowModel(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                entered.set()
                release.wait(5)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1",0), SlowModel) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                legacy = {"localcheck":{"url":f"http://127.0.0.1:{server.server_port}/v1","model":"offline-fixture",
                           "evidence":"fixture","context":16000,"scenarios":["academy"],"local_hours":[0,24]}}
                with patch.dict(os.environ, {"ACADEMY_PROVIDERS":json.dumps(legacy)}):
                    self.a=Academy(self.root/"data",clock=lambda:self.at)
                key=self.start(models=["localcheck"])
                prep=self.prepare(key)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    call=pool.submit(self.send,key,prep)
                    try:
                        self.assertTrue(entered.wait(3))
                        center.network(self.a,{"paused":True})
                        self.assertEqual(call.result(2)["state"],"unknown")
                        reopened=Academy(self.root/"data",clock=lambda:self.at)
                        self.assertTrue(center.view(reopened)["network_paused"])
                    finally:
                        release.set()
            finally:
                server.shutdown()
                thread.join(3)
