import json
import os
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

from academy import providers, router
from academy.core import Academy
from academy.curriculum import solve
from academy.management import Problem, manage


def uid():
    return str(uuid.uuid4())


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.folder=self.enterContext(tempfile.TemporaryDirectory())
        configs={}
        for alias,rank,provider in (("small",1,"first"),("alias",2,"first"),("large",3,"second"),("locked",4,"third")):
            configs[alias]=dict(url="http://127.0.0.1:1/v1",model=alias,revision="test-1",
                provider=provider,capacity_rank=rank,cost_rank=rank,scenarios=["router"] if alias!="locked" else ["academy"])
        self.enterContext(patch.dict(os.environ,{"ACADEMY_API_URL":"","ACADEMY_MODEL":"",
            "ACADEMY_PROVIDERS":json.dumps(configs),"ACADEMY_DAILY_TOKENS":"1000000","ACADEMY_TZ":"UTC"}))
        self.clock=datetime(2026,11,30,12,tzinfo=timezone.utc)
        self.restart()

    def restart(self):
        self.a=Academy(self.folder,clock=lambda:self.clock)
        self.a.recover()

    def create(self,**options):
        request=dict(id=uid(),role="planner",goal="Проверить зависимости и приоритет задач",models=["small","large"],explore=True)
        return router.create(self.a,request|options)["id"]

    def state(self,task):
        return router.inspect(self.a,task)

    def step(self,task,call=None,request_id=None):
        plan=self.state(task)["next"]
        with patch("academy.providers.invoke",side_effect=call or self.correct):
            return router.step(self.a,task,request_id or uid(),plan["model"],plan["position"])

    @staticmethod
    def correct(job):
        return {"usage":31,"answer":{"ids":solve(job["role"],job["data"])}}

    def test_unknown_policy_and_cost_escalation(self):
        unknown=self.create(explore=False)
        status=self.state(unknown)
        self.assertEqual(status["status"],"waiting")
        self.assertEqual({c["evidence"]["level"] for c in status["candidates"]},{"unknown"})
        task=self.create(models=["locked","large","small"],allow_switch=True)
        self.assertEqual(self.state(task)["next"]["model"],"small")
        self.step(task,lambda job:{"usage":30,"answer":{}})
        self.assertEqual(self.state(task)["next"]["reason"],"escalate")
        self.assertEqual(self.state(task)["next"]["model"],"large")
        self.step(task)
        self.assertEqual(self.state(task)["status"],"passed")
        self.assertEqual(self.state(task)["totals"]["calls"],2)

    def test_model_evidence_changes_selection(self):
        from academy.trials import environment
        with self.a.transaction() as db:
            for model in ("small","large"):
                for _ in range(1):
                    db.execute("""INSERT INTO runs(id,role,mode,model,source,label,day,started,status,units,metering,payload,project,module,environment)
                        VALUES(?,'planner','exam',?,?,'fixture','old','old','passed',0,'reported','{}','AI Academy','base',?)""",
                        (uid(),model,self.a.config[model]["source"],json.dumps(environment(self.a,model))))
        task=self.create(explore=False)
        self.assertEqual(self.state(task)["next"]["model"],"small")
        self.a.models["small"]["revision"]="new"
        self.assertEqual(self.state(task)["next"]["model"],"large")

    def test_no_limit_bypass_and_allowed_failure_switch(self):
        limited=self.create(models=["small","alias","large"],allow_switch=True)
        def unavailable(status):
            def call(job):
                raise providers.Unavailable(status,60)
            return call
        self.step(limited,unavailable(429))
        self.assertEqual(self.state(limited)["status"],"blocked")
        other=self.create(models=["alias"])
        self.assertEqual(self.state(other)["candidates"][0]["excluded"],"unavailable")
        self.clock+=timedelta(seconds=61)
        task=self.create(models=["small","alias","large"],allow_switch=True)
        self.step(task,unavailable(503))
        self.assertEqual(self.state(task)["next"]["model"],"large")
        self.assertEqual(self.state(task)["next"]["reason"],"availability")

    def test_relevance_dedup_retry_context_and_privacy(self):
        ids=[]
        for body in ("Приоритет задачи определяется после сверки зависимостей.",
                     "Приоритет задачи определяется после сверки зависимостей!",
                     "Герметичность резервуара измеряется манометром.",
                     "Приоритет и зависимости: сверяй каждую строку.",
                     "Проверить приоритет, затем сравнить порядок.",
                     "Приоритет зависит от категории и времени.",
                     "Приоритет бывает высоким."):
            event=manage(self.a,"memory",dict(scope="collective",category="strategy",body=body,origin="Ручная проверка"))
            mid=self.a.info()["memory"][0]["id"]
            ids.append(mid)
            manage(self.a,"review",dict(id=mid,verdict="verified",evidence="Рецензировано"))
        task=self.create(strategy="context_retry",models=["small"],context_bytes=2500)
        self.step(task,lambda job:{"usage":21,"answer":{}})
        first=self.state(task)["attempts"][0]["context_snapshot"]
        self.assertNotIn(ids[2],[m["id"] for m in first])
        self.assertEqual(self.state(task)["next"]["reason"],"extra_context")
        self.step(task)
        report=self.state(task)
        contents=[m["id"] for m in report["attempts"][1]["context_snapshot"]]
        self.assertNotIn(ids[2],contents)
        self.assertFalse(set(ids[:2])<=set(contents))
        self.assertGreater(len(contents),len(first))
        self.assertTrue(report["context_results"])
        run=report["attempts"][1]["id"]
        self.assertIsNone(self.a.run_detail(run)["expected"])
        self.assertEqual(self.a.info()["examples"],[])

    def test_decomposition_and_blind_verification(self):
        for strategy,models,module in (("decompose",["small"],"revision"),("verify",["small","large"],"base")):
            task=self.create(strategy=strategy,models=models,module=module,max_calls=2)
            seen=[]
            def check(job):
                seen.append(json.loads(job["messages"][1]["content"]))
                return self.correct(job)
            self.step(task,check)
            self.step(task,check)
            report=self.state(task)
            self.assertEqual(report["status"],"passed")
            self.assertEqual(report["totals"]["calls"],2)
            if strategy=="verify":
                self.assertEqual(seen[0],seen[1])
                self.assertNotEqual(report["attempts"][0]["source"],report["attempts"][1]["source"])
            else:
                self.assertFalse(set(r["id"] for r in seen[0]["input"]["records"]) &
                                 set(r["id"] for r in seen[1]["input"]["records"]))

    def test_recovery_idempotency_stale_position_and_call_cap(self):
        task=self.create(max_calls=2)
        request=uid()
        def crash(job):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.step(task,crash,request)
        self.restart()
        self.assertEqual(self.state(task)["next"]["reason"],"resume")
        with patch("academy.providers.invoke") as send:
            self.assertTrue(router.step(self.a,task,request,"small",0)["replayed"])
            with self.assertRaises(Problem):
                router.step(self.a,task,uid(),"small",0)
            send.assert_not_called()
        self.step(task,lambda job:{"usage":2,"answer":{}})
        self.assertEqual(self.state(task)["status"],"blocked")
        self.assertEqual(self.state(task)["totals"]["calls"],2)

    def test_token_deadline_and_local_stop(self):
        cheap=self.create(max_tokens=16)
        self.assertEqual(self.state(cheap)["next"],None)
        expiring=self.create(max_seconds=1)
        self.clock+=timedelta(seconds=2)
        self.assertEqual(self.state(expiring)["status"],"expired")
        task=self.create()
        started=threading.Event()
        def wait(job):
            started.set()
            for _ in range(100):
                if job["cancel"].is_set():
                    return self.correct(job)
                threading.Event().wait(.01)
            raise AssertionError("stop did not arrive")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.step,task,wait)
            self.assertTrue(started.wait(2))
            router.stop(self.a,task)
            self.assertEqual(future.result(timeout=5)["status"],"stopped")
        self.restart()
        self.assertEqual(self.state(task)["status"],"stopped")
        self.assertEqual(self.step(self.create())["status"],"passed")

    def test_external_budget_reserves_before_network_and_stops_at_reported_usage(self):
        configuration=dict(url="https://unused.example/v1",model="approved",revision="fixed",approved=True,
            provider="pilot",scenarios=["router"],daily_usd_micro=500000,
            input_usd_micro_per_million=1000000,output_usd_micro_per_million=2000000,
            profile_daily_usd_micro=100000)
        os.environ["ACADEMY_PROVIDERS"]=json.dumps({"pilot":configuration})
        self.restart()
        under=self.create(models=["pilot"],max_cost_micro=1)
        self.assertEqual(self.state(under)["candidates"][0]["excluded"],"task_money_budget")
        task=self.create(models=["pilot"],max_cost_micro=20000)
        def inspect_reserved(job):
            running=self.state(task)
            self.assertEqual(running["status"],"running")
            self.assertGreater(running["totals"]["cost_micro"],0)
            return {"usage":25000,"answer":{}}
        self.step(task,inspect_reserved)
        report=self.state(task)
        self.assertEqual(report["totals"]["cost_micro"],50000)
        self.assertEqual(report["status"],"blocked")

    def test_rate_based_cost_ranking_context_window_and_profile_ceiling(self):
        common=dict(model="approved",revision="fixed",approved=True,scenarios=["router"],daily_usd_micro=900000)
        profiles={
            "expensive":dict(common,url="https://expensive.example/v1",cost_rank=1,
                input_usd_micro_per_million=3000000,output_usd_micro_per_million=5000000),
            "affordable":dict(common,url="https://affordable.example/v1",cost_rank=9,
                input_usd_micro_per_million=1000000,output_usd_micro_per_million=1000000),
            "small_window":dict(common,url="https://window.example/v1",context=128,
                input_usd_micro_per_million=1,output_usd_micro_per_million=1),
            "capped":dict(common,url="https://capped.example/v1",profile_daily_usd_micro=1,
                input_usd_micro_per_million=1000000,output_usd_micro_per_million=1000000)}
        os.environ["ACADEMY_PROVIDERS"]=json.dumps(profiles)
        self.restart()
        task=self.create(models=list(profiles),max_cost_micro=50000)
        report=self.state(task)
        self.assertEqual(report["next"]["model"],"affordable")
        excluded={r["model"]:r.get("excluded") for r in report["candidates"]}
        self.assertEqual(excluded["small_window"],"token_or_context_budget")
        self.assertEqual(excluded["capped"],"daily_money_budget")
