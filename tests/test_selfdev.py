import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from academy import selfdev, selfdev_policy
from academy.core import Academy, Problem


class SelfDevelopmentTests(unittest.TestCase):
    def setUp(self):
        temp=self.enterContext(TemporaryDirectory())
        self.directory=temp
        self.academy=Academy(temp)
        self.key=selfdev.create(self.academy,{"project":"Selfdev QA"})["id"]

    def design(self,response=None):
        req=dict(id=str(uuid4()),mode="selfdev",model="simulator",role="developer",
                 job_role="teacher",project="Selfdev QA",selfdev_job=self.key)
        if response is None:
            return self.academy.run(req)
        with patch("academy.providers.invoke",return_value={"answer":response,"usage":0}) as invoke:
            result=self.academy.run(req)
            prompt=invoke.call_args.args[0]["messages"][1]["content"]
            self.assertNotIn("known-regression",prompt)
            self.assertNotIn("api_key",prompt)
            self.assertNotIn("def solve",prompt)
            return result

    def view(self):
        return selfdev.state(self.academy,self.key)

    def test_cycle_preserves_stable_and_persists_confirmed_memory(self):
        active=Path(selfdev.source_review.__file__).with_name("curriculum.py")
        original=hashlib.sha256(active.read_bytes()).hexdigest()
        self.assertIn("grade",[f["name"] for item in selfdev.index("grade") for f in item["functions"]])
        self.assertEqual(self.design()["status"],"passed")
        with self.assertRaises(Problem):
            selfdev.decide(self.academy,self.key,{"verdict":"approved","note":"Слишком рано."})
        self.assertEqual(self.view()["stage"],"prepared")
        result=selfdev.run_checks(self.academy,self.key)["report"]
        self.assertFalse(result["before"]["known_regression_passed"])
        self.assertEqual(result["before"]["passed"],46)
        self.assertEqual(result["after"]["passed"],54)
        self.assertEqual(result["regressions"],[])
        self.assertNotEqual(result["experimental_base_sha"],result["experimental_candidate_sha"])
        self.assertIn("--- a/academy/curriculum.py",self.view()["diff"])
        self.assertEqual(self.academy.info()["memory"],[])
        self.academy=Academy(self.directory)
        decision=selfdev.decide(self.academy,self.key,{"verdict":"approved","note":"Протокол проверен."})
        self.assertEqual(self.view()["memory"],decision["memory"])
        self.assertEqual(self.academy.info()["memory"][0]["status"],"verified")
        self.assertEqual(self.academy.info()["examples"],[])
        self.assertEqual(hashlib.sha256(active.read_bytes()).hexdigest(),original)
        with self.assertRaises(Problem):
            selfdev.decide(self.academy,self.key,{"verdict":"approved","note":"Повтор."})

    def test_rejects_unsafe_model_patch_and_has_attempt_limit(self):
        for source in ('def grade(expected, answer):\n    return open("/etc/passwd")',
                       'def grade(expected, answer):\n    import socket\n    return False, "x"',
                       'def grade(expected, answer):\n    return answer.__class__',
                       'def grade(expected, answer):\n    return False, "x"\ndef check():\n    return True'):
            with self.assertRaises(selfdev_policy.InvalidPatch):
                selfdev_policy.validate(source)
        bad={"analysis":"Причина","design":"Попытка","replacement":'def grade(expected, answer):\n    return open("/etc/passwd")'}
        for _ in range(3):
            self.assertEqual(self.design(bad)["status"],"failed")
        with patch("academy.providers.invoke") as invoke,self.assertRaises(Problem):
            self.design()
        invoke.assert_not_called()
        self.assertEqual(self.view()["stage"],"diagnosed")
        self.assertEqual(self.academy.info()["memory"],[])

    def test_protected_rubric_rejects_contract_preserving_wrong_patch(self):
        bad=dict(analysis="Гипотеза",design="План",replacement='def grade(expected, answer):\n    return True, "ok"')
        self.assertEqual(self.design(bad)["status"],"passed")
        report=selfdev.run_checks(self.academy,self.key)["report"]
        self.assertFalse(report["accepted"])
        self.assertTrue(report["regressions"])
        with self.assertRaises(Problem):
            selfdev.decide(self.academy,self.key,{"verdict":"approved","note":"Недопустимо."})
        selfdev.decide(self.academy,self.key,{"verdict":"rejected","note":"Эталон не пройден."})
        self.assertEqual(self.view()["stage"],"rejected")
        self.assertEqual(self.academy.info()["memory"],[])

    def test_recovery_and_stale_base(self):
        self.design()
        with self.academy.transaction() as db:
            db.execute("UPDATE selfdev_jobs SET stage='checking' WHERE id=?",(self.key,))
        self.academy=Academy(self.directory)
        self.academy.recover()
        self.assertEqual(self.view()["stage"],"prepared")
        self.assertEqual(self.view()["events"][-1]["event"],"interrupted")
        with self.academy.transaction() as db:
            db.execute("UPDATE selfdev_jobs SET base_sha='old' WHERE id=?",(self.key,))
        self.assertTrue(self.view()["stale"])
        with patch("academy.selfdev_lab.compare") as lab,self.assertRaises(Problem):
            selfdev.run_checks(self.academy,self.key)
        lab.assert_not_called()

    def test_no_fallback_when_isolation_is_unavailable(self):
        self.design()
        with patch("academy.selfdev_lab.run",side_effect=RuntimeError("seccomp unavailable")):
            report=selfdev.run_checks(self.academy,self.key)["report"]
        self.assertFalse(report["accepted"])
        self.assertIn("seccomp",report["error"])
        self.assertEqual(self.view()["stage"],"failed")
