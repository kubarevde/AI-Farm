"""Воспроизводимый протокольный стенд. Оба HTTP-ответчика — программы без весов LLM."""
import csv
import io
import json
import os
import sys
import tempfile
import threading
import uuid
from contextlib import ExitStack
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from academy.core import Academy
from academy.management import manage


def fixture(protocol,log):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            expected="/api/chat" if protocol=="ollama" else "/v1/chat/completions"
            if self.path!=expected: return self.send_error(404)
            task=json.loads(req["messages"][1]["content"])
            dataset=task["input"]
            rows=list(csv.DictReader(io.StringIO(dataset["files"][0]["content"])))
            # Самостоятельная реализация решения тестового задания, без импорта программного эталона.
            ids=[]
            for row in rows:
                if row["archived"]=="yes" or not row["owner"]: continue
                if all(dep in dataset["completed"] for dep in row["deps"].split("|") if dep):
                    ids.append(row["id"])
            if dataset["level"]==3: ids=ids[:3]
            answer=json.dumps({"ids":ids,"method":"Проверить ответственного, зависимости, архивность и порядок строк."},ensure_ascii=False)
            log.append((protocol,req,task))
            if protocol=="ollama":
                packet={"message":{"content":answer},"done":True}
            else:
                packet={"choices":[{"message":{"content":answer}}]}
            # Токенизатора у стенда нет. Сервер не сообщает вымышленные значения usage.
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(packet).encode())
        def log_message(self,*args): pass
    return Handler


def run():
    with ExitStack() as stack:
        root=stack.enter_context(tempfile.TemporaryDirectory())
        profiles={}
        log=[]
        for name,kind,rank in (("mentor","openai",2),("local","ollama",1)):
            srv=stack.enter_context(ThreadingHTTPServer(("127.0.0.1",0),fixture(kind,log)))
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            stack.callback(srv.shutdown)
            profiles[name]=dict(url=f"http://127.0.0.1:{srv.server_port}"+("/v1" if kind=="openai" else ""),
                protocol=kind,model=name,revision=name+"-fixture-1",capacity_rank=rank,cost_rank=rank,
                generation={"temperature":0,"seed":23},context=32768,evidence="fixture")
        stack.enter_context(patch.dict(os.environ,{"ACADEMY_PROVIDERS":json.dumps(profiles),"ACADEMY_API_URL":"","ACADEMY_MODEL":"",
                        "ACADEMY_DAILY_TOKENS":"1000000","ACADEMY_TZ":"UTC"}))
        clock=lambda:datetime(2026,11,30,12,tzinfo=timezone.utc)
        a=Academy(root,clock=clock)
        def session(mode,model,job_role="executor",**options):
            return a.run(dict(id=str(uuid.uuid4()),role="planner",module="file",level=2,mode=mode,model=model,job_role=job_role,**options))
        session("practice","mentor","teacher")
        skill=a.info()["skills"][0]
        assert session("exam","local","examiner",skill_id=skill["id"])["status"]=="passed"
        manage(a,"activate",{"id":skill["id"]})
        manage(a,"memory",dict(category="strategy",scope="collective",body="Проверить зависимости каждой строки.",origin="Проверено на учебном CSV"))
        manage(a,"review",dict(id=a.info()["memory"][0]["id"],verdict="verified",evidence="Ручная сверка"))
        series=manage(a,"series",dict(role="planner",module="file",level=2,models=["mentor","local"],size=3))["result"]
        plan=a.info()["series"][0]
        for slot in plan["slots"]:
            assert a.run({"id":str(uuid.uuid4()),"slot":slot["id"]})["status"]=="passed"
        report=a.info()["series"][0]
        assert report["id"]==series and report["complete"] and not report["recommended"]
        assert len(report["results"])==8 and len(log)==26
        assert all(x["quality"]==100 and x["reserved"]==3 for x in report["results"])
        cross=[e for e in report["effects"] if e["left"][0]!=e["right"][0]]
        assert len(cross)==1 and cross[0]["f1_delta"]==0
        by_task={}
        for protocol,req,task in log[2:]:
            checksum=task["input"]["files"][0]["sha256"]
            by_task.setdefault(checksum,[]).append((protocol,bool(task["prior_method"]),bool(task["verified_memory"])))
            assert "expected" not in task and "ids" not in task["input"]
            if protocol=="ollama":
                assert req["options"]["num_ctx"]==32768 and req["options"]["seed"]==23 and not req["stream"]
            else:
                assert req["temperature"]==0 and req["seed"]==23
        assert len(by_task)==3 and all(len(set(arms))==8 for arms in by_task.values())
        # Удаление учителя из конфигурации, смена процесса, локальная практика с тем же опытом.
        del profiles["mentor"]
        os.environ["ACADEMY_PROVIDERS"]=json.dumps(profiles)
        a=Academy(root,clock=clock)
        after=session("practice","local","student")
        assert a.run_detail(after["id"])["skill_id"]==skill["id"]
        assert log[-1][2]["prior_method"]==skill["method"] and log[-1][2]["verified_memory"]
        return {k:report[k] for k in ("id","size","complete","results","effects","recommended")} | {
            "source":"две программные HTTP-фикстуры, без языковой модели",
            "distinct_inputs":len(by_task),"total_requests":len(log),"portable_skill":skill["uid"],
            "training_effect_claim":False}


if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False,indent=2))
