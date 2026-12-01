import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch

from academy import adapters,engine,modules,trials
from academy.core import Academy,Problem,SCHEMA
from academy.curriculum import exercise,solve
from academy.learning import migrate_v2
from academy.management import manage
from experiment import run as protocol_experiment


class EngineTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=temp.name
        env=patch.dict(os.environ,{"ACADEMY_PROVIDERS":"{}","ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_TZ":"UTC"})
        env.start()
        self.addCleanup(env.stop)
        self.a=Academy(self.folder,clock=lambda:datetime(2026,11,30,12,tzinfo=timezone.utc))

    def run_one(self,mode,**opts):
        req=dict(role="planner",module="file",level=1,model="simulator",mode=mode,id=str(uuid.uuid4()))
        return self.a.run(req|opts)

    def qualify(self):
        self.run_one("practice")
        self.run_one("exam")
        skill=self.a.info()["skills"][0]
        manage(self.a,"activate",{"id":skill["id"]})
        return skill

    def series(self,**args):
        key=manage(self.a,"series",dict(role="planner",module="file",size=3,models=["simulator"])|args)["result"]
        return next(s for s in self.a.info()["series"] if s["id"]==key)

    def slot(self,slot):
        return self.a.run({"id":str(uuid.uuid4()),"slot":slot["id"]})

    def profile(self):
        with self.a.connect() as db:
            return engine.profile(db,"planner","AI Academy","simulator",trials.environment(self.a,"simulator"))

    def test_adaptive_path_and_degradation(self):
        self.assertEqual(self.profile()["plan"]["mode"],"diagnostic")
        with patch("academy.providers.invoke",return_value={"answer":{},"usage":0}):
            self.run_one("diagnostic",module="base")
        self.assertEqual(self.profile()["plan"]["mode"],"practice")
        self.assertIn("JSON",self.profile()["plan"]["reason"])
        self.run_one("practice",module="base")
        self.assertEqual(self.profile()["plan"]["mode"],"exam")
        self.run_one("exam",module="base")
        self.run_one("exam",module="base")
        self.assertEqual(self.profile()["plan"]["module"],"file")
        with patch("academy.providers.invoke",return_value={"answer":{},"usage":0}):
            self.run_one("exam",module="base")
        self.assertTrue(self.profile()["map"][0]["degraded"])
        self.assertEqual(self.profile()["plan"]["module"],"base")

    def test_modules_and_readonly_file_edges(self):
        for role in modules.FILE_MODULES:
            for kind in ("file","handoff"):
                for level in (1,2,3):
                    data=exercise(role,True,seed=912,level=level,holdout=True,module=kind)
                    self.assertIn("K-",data["files"][0]["content"])
                    self.assertFalse(any("expected_ids" in f for f in data["files"]))
                    truth=solve(role,data)
                    self.assertTrue(truth)
                    if level==3: self.assertLessEqual(len(truth),3)
        rows="id,document,revision,field,archived\na,d,1,X,no\nb,d,1,Y,no\nc,d,2,Y,no\nd,d,1,,yes\n"
        self.assertEqual(modules.reference("clerk",dict(module="file",level=2,files=[dict(content=rows)])),["a","b"])
        data=dict(module="handoff",level=1,files=[dict(content="id,claim,archived\na,ok,no\nb,ok,no\nc,review,no\n"),
            dict(content=json.dumps([{"ref":"a","finding":"ok"},{"ref":"b","finding":"ok"},{"ref":"b","finding":"review"}]))])
        self.assertEqual(modules.reference("quality",data),["b","c"])

    def test_transfer_ollama_openai_and_local_switch(self):
        report=protocol_experiment()
        self.assertEqual(report["total_requests"],27)
        self.assertIsNone(report["recommended"])

    def test_temporal_series_requires_baselines_then_fresh_exam(self):
        s=self.series(design="longitudinal")
        full=next(t for t in s["slots"] if t["arm"]=="full")
        with self.assertRaises(Problem): self.slot(full)
        self.qualify()
        with self.assertRaises(Problem): manage(self.a,"series_freeze",{"series":s["id"]})
        for t in s["slots"]:
            if t["arm"]=="bare": self.slot(t)
        with self.assertRaises(Problem): manage(self.a,"series_freeze",{"series":s["id"]})
        self.run_one("practice")
        with self.assertRaises(Problem): manage(self.a,"series_freeze",{"series":s["id"]})
        self.run_one("exam")
        manage(self.a,"series_freeze",{"series":s["id"]})
        for t in s["slots"]:
            if t["arm"]!="bare": self.slot(t)
        report=self.a.info()["series"][0]
        self.assertTrue(report["complete"])
        self.assertTrue(all(e["f1_delta"]==0 for e in report["effects"]))
        self.assertEqual(len(self.a.info()["skills"]),1)

    def test_closed_inputs_frozen_memory_and_no_replay(self):
        self.qualify()
        s=self.series()
        t=next(x for x in s["slots"] if x["arm"]=="full")
        manage(self.a,"memory",dict(scope="collective",category="knowledge",body="Позднее дополнение.",origin="акт 17"))
        late=self.a.info()["memory"][0]["id"]
        manage(self.a,"review",dict(id=late,verdict="verified",evidence="проверено"))
        old=dict(id=str(uuid.uuid4()),slot=t["id"])
        with patch("academy.providers.invoke",side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            self.a.run(old)
        self.a=Academy(self.folder)
        self.a.recover()
        self.assertEqual(self.a.run(old)["status"],"interrupted")
        result=self.slot(t)
        rec=self.a.run_detail(result["id"])
        self.assertNotIn(late,rec["context"])
        self.assertIsNone(rec["expected"])
        self.assertFalse(rec["payload"])
        with self.assertRaises(Problem): self.slot(t)
        self.assertFalse(any(m["origin"]==result["id"] for m in self.a.info()["memory"]))
        self.assertFalse(any(e["run"]==result["id"] for e in self.a.info()["examples"]))
        with self.assertRaises(Problem):
            manage(self.a,"memory",dict(scope="collective",category="method",body="Из контроля",origin=result["id"]))

    def test_rights_grant_revoke_and_provenance(self):
        run=self.run_one("practice")["id"]
        exam=self.run_one("exam")["id"]
        def export(purpose):
            with self.a.connect() as db: return list(engine.export_examples(db,purpose))
        self.assertEqual(export("lora"),[])
        with self.assertRaises(Problem): manage(self.a,"license",dict(run=exam,uses=["lora"],basis="тест"))
        manage(self.a,"license",dict(run=run,uses=["lora","fine-tuning"],basis="Собственные синтетические материалы и разрешённый ответ"))
        example=export("lora")[0]
        self.assertEqual(example["provenance"]["run"],run)
        self.assertEqual(len(example["messages"]),2)
        self.assertEqual(export("distillation"),[])
        self.assertNotIn("prior_method",example["messages"][0]["content"])
        manage(self.a,"license",dict(run=run,uses=[],basis="отзыв"))
        self.assertEqual(export("lora"),[])

    def test_skill_dedup_errors_revision_and_no_execution(self):
        with patch("academy.providers.invoke",return_value={"answer":{},"usage":0}):
            for _ in range(3): self.run_one("practice")
        skill=self.a.info()["skills"][0]
        self.assertEqual(len(self.a.info()["skills"]),1)
        self.assertFalse(skill["active"])
        self.assertIn("Повтор ошибки",json.loads(skill["spec"])["reason"])
        marker=Path(self.folder)/"executed"
        revised=manage(self.a,"revise_skill",{"id":skill["id"],"method":"touch "+str(marker)})["result"]
        with self.assertRaises(Problem): manage(self.a,"activate",{"id":revised})
        self.run_one("exam",skill_id=revised)
        self.assertFalse(marker.exists())
        self.assertFalse(self.a.info()["skills"][0]["active"])

    def test_migration_from_v2_preserves_ids_and_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            with sqlite3.connect(Path(folder)/"academy.sqlite3") as db:
                db.executescript(SCHEMA)
                migrate_v2(db)
                payload=json.dumps(exercise("planner",False))
                for run,mode in (("p","practice"),("e","exam")):
                    db.execute("""INSERT INTO runs(id,role,mode,model,source,label,day,started,status,units,metering,payload)
                        VALUES(?,'planner',?,'old','old-api','Старая','1','1','passed',0,'reported',?)""",(run,mode,payload))
                db.execute("INSERT INTO skills(role,source,label,version,method,created_run,verified_run,active) VALUES('planner','old-api','Старая',2,'Порядок','p','e',1)")
                for origin in ("p","e"):
                    db.execute("""INSERT INTO memory(family,version,scope,owner,category,body,origin,status,created)
                        VALUES(?,1,'individual','planner','experiment','Старое наблюдение',?,'verified','1')""",(origin,origin))
            a=Academy(folder)
            uid=a.info()["skills"][0]["uid"]
            self.assertEqual(Academy(folder).info()["skills"][0]["uid"],uid)
            self.assertEqual(len(a.info()["memory"]),2)
            r=a.run(dict(role="planner",mode="practice",model="simulator",id=str(uuid.uuid4())))
            rec=a.run_detail(r["id"])
            self.assertEqual(rec["skill_used"],2)
            self.assertEqual(rec["context"],[1])
            with a.connect() as db:
                self.assertEqual(db.execute("pragma foreign_key_check").fetchall(),[])
                self.assertEqual(db.execute("pragma user_version").fetchone()[0],10)

    def test_router_rejects_partial_stale_or_fixture(self):
        conf={n:dict(url="http://127.0.0.1:1",model=n,revision=n+"-v1",cost_rank=i,capacity_rank=i)
              for i,n in enumerate(("small","large"),1)}
        with patch.dict(os.environ,{"ACADEMY_PROVIDERS":json.dumps(conf)}):
            self.a=Academy(self.folder,clock=self.a.clock)
            self.qualify()
            series=self.series(models=list(conf))
            def result(job):
                return {"answer":{"ids":solve(job["role"],job["data"])},"usage":1}
            with patch("academy.providers.invoke",side_effect=result):
                for t in series["slots"][:-1]: self.slot(t)
                self.assertIsNone(self.a.info()["series"][0]["recommended"])
                self.slot(series["slots"][-1])
            self.assertEqual(self.a.info()["series"][0]["recommended"],"small")
            self.a.config["small"]["revision"]="small-v2"
            self.a.models["small"]["revision"]="small-v2"
            self.assertEqual(self.a.info()["series"][0]["recommended"],"large")
            self.a.models["large"]["evidence"]="fixture"
            self.assertIsNone(self.a.info()["series"][0]["recommended"])

    def test_generation_drift_stops_before_call(self):
        self.qualify()
        s=self.series()
        with patch.object(adapters,"PROMPT_VERSION","changed"),patch("academy.providers.invoke") as send:
            with self.assertRaises(Problem): self.slot(s["slots"][0])
            send.assert_not_called()
