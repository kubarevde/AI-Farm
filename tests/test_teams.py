import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
from datetime import datetime,timezone

from academy import teams, selfdev, providers
from academy.core import Academy, Problem
from academy.curriculum import solve
from academy.management import manage


def uid():
    return str(uuid4())


class TeamsTests(unittest.TestCase):
    def setUp(self):
        self.path=self.enterContext(TemporaryDirectory())
        models={k:dict(url=f"http://127.0.0.1:{20000+i}/v1",model=k,revision="test",provider=k,
                        cost_rank=i,capacity_rank=i,scenarios=["team","router","selfdev"],evidence="fixture")
                for i,k in enumerate(("small","peer","strong"),1)}
        self.enterContext(patch.dict(os.environ,{"ACADEMY_PROVIDERS":json.dumps(models),"ACADEMY_API_URL":"",
            "ACADEMY_MODEL":"","ACADEMY_TZ":"UTC","ACADEMY_DAILY_TOKENS":"1000000"}))
        self.restart()

    def restart(self):
        self.a=Academy(self.path,clock=lambda:datetime(2026,11,30,12,tzinfo=timezone.utc))
        self.a.recover()

    def create(self,**opts):
        return teams.create(self.a,dict(id=uid(),role="clerk",module="revision",explore=True,**opts))["id"]

    def read(self,key):
        return teams.report(self.a,key)

    def request(self,key,node=None,run=None):
        r=self.read(key)
        n=next(n for n in r["nodes"] if n["ready"] and (node is None or n["id"]==node))
        return dict(id=key,node=n["id"],revision=r["revision"],run=run or uid(),model=n.get("model"))

    def step(self,key,node=None,invoke=None):
        return self.execute(self.request(key,node),invoke)

    def execute(self,request,invoke=None):
        if invoke is None:
            return teams.step(self.a,request)
        with patch("academy.providers.invoke",side_effect=invoke):
            return teams.step(self.a,request)

    @staticmethod
    def correct(job):
        return {"answer":{"ids":solve(job["role"],job["data"])},"usage":15}

    def test_council_blind_alternatives_contradiction_and_verified_experience(self):
        key=self.create(strategy="council",models=["small","peer"])
        prompts=[]
        def model(job):
            prompts.append(job["messages"])
            return self.correct(job) if len(prompts)==1 else {"answer":{"ids":["intentionally-incorrect"]},"usage":15}
        self.step(key,"answer-a",model)
        self.step(key,"answer-b",model)
        self.assertEqual(prompts[0],prompts[1])
        calls=self.read(key)["calls"]
        self.assertNotEqual(calls[0]["source"],calls[1]["source"])
        decision=self.step(key,"compare")["result"]
        self.assertTrue(decision["contradiction"])
        self.assertEqual(decision["passing"],[0])
        self.step(key,"verify")
        self.assertEqual(self.read(key)["status"],"done")
        self.assertEqual(self.a.info()["memory"],[])
        teams.approve(self.a,dict(id=key,note="Проверено оператором."))
        self.assertEqual(self.a.info()["memory"][0]["origin"],"team:"+key)
        self.assertEqual(self.a.info()["examples"],[])

    def test_no_majority_and_cancelled_group(self):
        key=self.create(strategy="council",models=["small","peer"])
        for n in ("answer-a","answer-b"):
            self.step(key,n,lambda job:{"answer":{"ids":["wrong"]},"usage":15})
        outcome=self.step(key,"compare")["result"]
        self.assertFalse(outcome["contradiction"])
        self.assertTrue(outcome["operator_required"])
        self.assertEqual(self.step(key,"verify")["status"],"failed")
        fresh=self.create(strategy="parallel")
        self.assertEqual(sum(n["ready"] for n in self.read(fresh)["nodes"]),2)
        teams.stop(self.a,dict(id=fresh,group="review"))
        self.assertEqual({n["status"] for n in self.read(fresh)["nodes"]},{"cancelled"})

    def test_sequence_handoff_and_budget(self):
        key=self.create(strategy="sequence",models=["small"],max_calls=2)
        self.assertEqual([n["id"] for n in self.read(key)["nodes"] if n["ready"]],["first"])
        seen=[]
        def model(job):
            seen.append(json.loads(job["messages"][1]["content"]))
            return self.correct(job)
        self.step(key,"first",model)
        self.step(key,"second",model)
        self.assertEqual(seen[1]["verified_handoff"]["independent_check"],"passed")
        self.assertNotEqual(seen[0]["input"],seen[1]["input"])
        self.step(key,"compare")
        self.step(key,"verify")
        self.assertEqual(self.read(key)["totals"]["calls"],2)
        over=self.create(strategy="parallel",models=["small"],max_tokens=1)
        with patch("academy.providers.invoke") as invoke, self.assertRaises(Problem):
            self.execute(self.request(over)|{"model":"small"})
        invoke.assert_not_called()

    def test_recovery_no_automatic_repeat_and_idempotency(self):
        key=self.create(strategy="parallel",models=["small"])
        req=self.request(key,"first")
        with self.assertRaises(KeyboardInterrupt):
            self.execute(req,lambda job: (_ for _ in ()).throw(KeyboardInterrupt()))
        self.restart()
        self.assertEqual(self.read(key)["calls"][0]["status"],"interrupted")
        with patch("academy.providers.invoke") as send:
            self.assertEqual(self.execute(req)["status"],"interrupted")
            send.assert_not_called()
        self.step(key,"second",self.correct)
        self.assertEqual(self.read(key)["status"],"cancelled")
        self.assertEqual(self.read(key)["totals"]["calls"],2)

    def test_503_manual_reassign_and_429_terminal(self):
        def unavailable(code):
            def send(job):
                raise providers.Unavailable(code,20)
            return send
        key=self.create(strategy="direct",models=["small","peer"])
        self.step(key,invoke=unavailable(503))
        self.assertEqual(self.request(key)["model"],"peer")
        self.step(key,invoke=unavailable(429))
        self.assertEqual(self.read(key)["status"],"stopped")
        self.assertEqual(self.read(key)["totals"]["calls"],2)

    def test_collective_patch_with_protected_review(self):
        key=self.create(strategy="selfdev")
        self.step(key,"plan")
        job=self.read(key)["experiment"]
        self.step(key,"patch")
        with self.assertRaises(Problem):
            selfdev.run_checks(self.a,job)
        for n in ("security","test","audit"):
            self.step(key,n)
        before=self.a.info()["memory"]
        result=teams.approve(self.a,dict(id=key,note="Проверено на учебной копии."))
        self.assertTrue(result["memory"])
        self.assertEqual(len(self.a.info()["memory"]),len(before)+1)
        self.assertEqual(selfdev.state(self.a,job)["report"]["after"]["passed"],54)
        self.assertEqual(self.read(key)["status"],"done")

    def test_equal_budget_matrix_and_context_snapshot(self):
        key=uid()
        # Insert a reviewed memory before the suite. A later entry must not enter B or D.
        def note(body):
            manage(self.a,"memory",dict(scope="project",owner="Pilot",category="method",body=body,origin="Тест"))
            mid=self.a.info()["memory"][0]["id"]
            manage(self.a,"review",dict(id=mid,verdict="verified",evidence="Сверено"))
            return mid
        included=note("Сохрани порядок записей. Проверить подпись.")
        suite=teams.make_suite(self.a,dict(id=key,models=["small","peer"],strong="strong",role="clerk",
            module="revision",project="Pilot",goal="Проверить подпись",max_calls=2,explore=True))
        late=note("Подпись и порядок. Поздняя редакция.")
        inputs=[]
        for arm,tid in suite["teams"].items():
            self.assertEqual(self.read(tid)["spec"]["max_calls"],2)
            for _ in range(4):
                if self.read(tid)["status"]=="done":
                    break
                def model(job):
                    inputs.append(json.loads(job["messages"][1]["content"])["input"])
                    return self.correct(job)
                self.step(tid,invoke=model)
            used={m for r in self.read(tid)["calls"] for m in r["context"]}
            self.assertNotIn(late,used)
            self.assertEqual(included in used,arm in ("B","D"))
        summary=teams.suite_report(self.a,key)
        self.assertEqual(set(summary["arms"]),set("ABCDE"))
        self.assertTrue(all(a["metrics"]["passed"] for a in summary["arms"].values()))
        self.assertEqual(len(inputs),7)
        self.assertTrue(all(x==inputs[0] for x in inputs))
