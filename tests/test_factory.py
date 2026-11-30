import json
import os
import sqlite3
import signal
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from academy import factory, source_review, spending
from academy.core import Academy, Problem
from academy.curriculum import solve
from academy.management import manage


class FactoryTest(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.folder=Path(folder)
        self.enterContext(patch.dict(os.environ,{"ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_PROVIDERS":"{}","ACADEMY_TZ":"UTC"}))
        self.clock=lambda:datetime(2026,11,30,12,tzinfo=timezone.utc)
        self.academy=Academy(folder,clock=self.clock)

    def draft(self,**params):
        return manage(self.academy,"tool_draft",{"need":"Сверка ревизий",**params})["result"]

    def approve(self,key):
        report=manage(self.academy,"tool_check",{"id":key})["result"]
        self.assertEqual(report["passed"],report["total"])
        manage(self.academy,"tool_approve",{"id":key})

    def run_one(self,mode,**params):
        return self.academy.run(dict(role="clerk",model="simulator",module="revision",mode=mode,id=str(uuid.uuid4()),**params))

    def test_draft_rejection_approval_revision_and_rollback(self):
        bad=self.draft(code=dict(factory.TEMPLATE,delta="set"))
        report=manage(self.academy,"tool_check",{"id":bad})["result"]
        self.assertLess(report["passed"],report["total"])
        with self.assertRaises(Problem):
            manage(self.academy,"tool_approve",{"id":bad})
        a=self.draft()
        with self.assertRaises(Problem):
            manage(self.academy,"tool_approve",{"id":a})
        self.approve(a)
        b=self.draft(parent=a)
        self.approve(b)
        manage(self.academy,"tool_approve",{"id":a})
        self.academy=Academy(self.folder,clock=self.clock)
        self.assertEqual([t["id"] for t in self.academy.info()["tools"] if t["active"]],[a])
        record=self.academy.run_detail(self.run_one("practice",tool="active")["id"])
        self.assertEqual(record["tool_version"],a)
        self.assertTrue(record["payload"]["tool_observations"])

    def test_all_four_arms_freeze_reference_and_keep_controls_out_of_examples(self):
        key=self.draft()
        self.approve(key)
        self.run_one("practice")
        self.run_one("exam")
        manage(self.academy,"activate",{"id":self.academy.info()["skills"][0]["id"]})
        series_id=manage(self.academy,"series",dict(role="clerk",module="revision",models=["simulator"],size=3,tool_version=key))["result"]
        with self.academy.transaction() as db,self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE cases SET expected='[]' WHERE series=?",(series_id,))
        seen=[]
        def model(job):
            prompt=json.loads(job["messages"][1]["content"])
            seen.append(("tool_observations" in prompt["input"],bool(prompt["verified_memory"]),bool(prompt["prior_method"])))
            return {"answer":{"ids":solve(job["role"],job["data"])},"usage":0}
        plan=self.academy.info()["series"][0]
        with patch("academy.providers.invoke",side_effect=model):
            for slot in plan["slots"]:
                run=self.academy.run({"id":str(uuid.uuid4()),"slot":slot["id"]})
                self.assertEqual(run["status"],"passed")
                self.assertFalse(self.academy.run_detail(run["id"])["payload"])
        for tool,memory,skill in ((False,False,False),(False,True,False),(True,False,True),(True,True,True)):
            self.assertEqual(seen.count((tool,memory,skill)),3)
        self.assertEqual(len(self.academy.info()["examples"]),1)
        self.assertTrue(self.academy.info()["series"][0]["complete"])

    def test_model_draft_is_inactive_and_not_training_data(self):
        run=self.run_one("factory_design",job_role="teacher",need="Сверка составов строк")
        self.assertEqual(run["status"],"passed")
        self.assertFalse(self.academy.info()["tools"][0]["active"])
        self.assertEqual(self.academy.info()["examples"],[])

    def test_sandbox_fails_closed_for_non_dsl_and_denies_resources(self):
        with self.assertRaises(ValueError):
            factory.sandbox({"language":"python"},[{"before":"","after":""}])
        for code in ('os.open("/dev/null",os.O_RDONLY)','socket.socket()', 'os.fork()'):
            cmd='import os,socket; from academy.tool_worker import isolate; isolate(os.getppid()); '+code
            result=subprocess.run([sys.executable,"-c",cmd],capture_output=True,timeout=4)
            self.assertEqual(result.returncode,-signal.SIGSYS,code)

    def test_source_proposal_keeps_source_and_blocks_other_paths(self):
        with self.assertRaises(Problem):
            source_review.snapshot("../compose.yaml")
        before=source_review.snapshot("engine.py")
        manage(self.academy,"source_propose",{"path":before["path"],"sha256":before["sha256"],"body":"Добавить тест перестановки."})
        self.assertEqual(source_review.snapshot("engine.py"),before)

    def test_monetary_reserve_and_overrun(self):
        conf=dict(approved=True,daily_usd_micro=10,input_usd_micro_per_million=1000000,output_usd_micro_per_million=2000000)
        self.assertFalse(spending.configure({"approved":True},False))
        self.assertTrue(spending.configure(conf,False))
        with self.academy.transaction() as db:
            self.assertEqual(spending.reserve(db,conf,"2026-11-30",4,3),10)
            with self.assertRaises(Problem):
                spending.reserve(db,conf,"2026-11-30",5,3)
        self.assertEqual(spending.settle(conf,10,8),16)

    def test_external_rejection_before_call(self):
        with patch.dict(os.environ,{"ACADEMY_PROVIDERS":json.dumps({"remote":{"url":"https://example.invalid/v1","model":"m","approved":True}})}):
            self.academy=Academy(self.folder,clock=self.clock)
        with patch("academy.providers.invoke") as invoke,self.assertRaises(Problem):
            self.academy.run(dict(id=str(uuid.uuid4()),role="planner",mode="practice",model="remote"))
        invoke.assert_not_called()
