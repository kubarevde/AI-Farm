"""Dynamic orchestration regression, including real loopback wire payloads."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from academy import admission, orchestration as flow, teams, workspaces
from academy.core import Academy, Problem
from academy.dynamic_plan import compile_graph
from academy.workspace_formats import pack
from test_workspaces import fixture_parts


def example(*, file=None, second=False, third=False):
    first={"id":"data","op":"brief"} if file is None else {
        "id":"data","op":"search_docx","inputs":[file],"instruction":"оценка резерв"}
    groups=[{"id":"direction","parent":"main"},{"id":"unit","parent":"direction"},{"id":"expert","parent":"unit"}]
    nodes=[first,{"id":"answer","op":"infer","inputs":["data"],"group":"expert","instruction":"Выдели значение 7."}]
    if second:
        nodes.append({"id":"other","op":"infer","inputs":["data"],"instruction":"Независимо выдели значение."})
    if third:
        nodes.append({"id":"third","op":"infer","inputs":["data"],"instruction":"Независимая резервная оценка."})
    nodes.append({"id":"check","op":"compare" if second else "verify","role":"examiner",
                  "inputs":["answer","other"] if second else ["answer"],"instruction":"7"})
    if file is not None:
        nodes.append({"id":"archive_hash","op":"checksum","inputs":[file],"condition":{"node":"check","passed":True}})
    nodes.append({"id":"collect","op":"collect"})
    return {"nodes":nodes,"groups":groups}


@contextmanager
def http_fixture(reply,host="127.0.0.1"):
    seen=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            raw=self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(raw)
            status,outcome=reply(json.loads(raw))
            self.send_response(status)
            if status in (429,503):
                self.send_header("Retry-After","30")
            self.end_headers()
            if status==200:
                self.wfile.write(json.dumps({"choices":[{"message":{"content":json.dumps(outcome)}}]}).encode())
    server=ThreadingHTTPServer((host,0),Handler)
    thread=threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        # 127.0.0.2 is used only against an explicitly bound fixture.
        yield f"http://{host}:{server.server_port}/v1",seen
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def profile(url,*,capacity=1,account="test-account",cap=2):
    return {"url":url,"model":"fixture","revision":"fixture-1","scenarios":["orchestration"],
            "local_hours":[0,24],"local_server":True,"evidence":"fixture","context":32768,
            "capacity_rank":capacity,"provider":account,"parallel":{"provider":cap,"account":cap,"model":cap}}


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.path=self.enterContext(TemporaryDirectory())
        self.clock=lambda:datetime(2026,12,1,12,tzinfo=timezone.utc)

    def app(self,profiles=None,parallel=1):
        environ={"ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_API_KEY":"",
                "ACADEMY_PROVIDERS":json.dumps(profiles or {}),"ACADEMY_DYNAMIC_PARALLEL":str(parallel),
                "NO_PROXY":"127.0.0.1,127.0.0.2,localhost","no_proxy":"127.0.0.1,127.0.0.2,localhost"}
        self.enterContext(patch.dict(os.environ,environ))
        return Academy(self.path,clock=self.clock)

    def create(self,a,models=("simulator",),**kwargs):
        key=str(uuid4())
        workspaces.create(a,{"id":key,"goal":"Выделить подтверждённое значение 7","workflow":"dynamic",
                             "models":list(models),"explore":True,**kwargs})
        return key

    def request(self,key,node,version=1,model="simulator"):
        return {"id":key,"node":node,"version":version,"model":model,"run":str(uuid4())}

    def permit(self,a,request):
        preview=flow.preview(a,request)
        flow.consent(a,request|{"digest":preview["digest"]})
        return preview

    def draft(self,a,key,graph):
        report=workspaces.report(a,key)
        draft=flow.draft(a,{"id":key,"revision":report["revision"],"proposal":graph})
        return flow.approve(a,{"id":key,**draft})["version"]

    def stage(self,a,key,stage,version=1):
        return flow.local(a,self.request(key,stage,version))

    def test_exact_http_consent_planner_and_docx_path(self):
        source_id=None
        def reply(packet):
            data=json.loads(packet["messages"][1]["content"])
            return (200,example(file=source_id)) if "operations" in data else (200,{"value":"7","citation":1})
        with http_fixture(reply) as (url,seen):
            a=self.app({"local":profile(url)})
            key=self.create(a,("local",))
            raw=pack(fixture_parts())
            source_id=workspaces.upload(a,{"id":key,"name":"input.docx","content":b64encode(raw).decode()})["id"]
            start=self.request(key,"propose",0,"local")
            planned=self.permit(a,start)
            self.assertEqual(flow.send(a,start)["status"],"passed")
            self.assertEqual(sha256(seen[0]).hexdigest(),planned["sha256"])
            self.assertNotIn("Оценка",planned["payload"])
            report=workspaces.report(a,key)["dynamic"]
            flow.approve(a,{"id":key,"version":1,"digest":report["digest"]})
            self.assertEqual(self.stage(a,key,"data")["status"],"done")
            req=self.request(key,"answer",model="local")
            with self.assertRaises(Problem) as failure:
                flow.send(a,req)
            self.assertEqual(failure.exception.status,403)
            self.assertEqual(len(seen),1)
            exact=flow.preview(a,req)
            with self.assertRaises(Problem):
                flow.consent(a,req|{"digest":"0"*64})
            flow.consent(a,req|{"digest":exact["digest"]})
            a.config["local"]["generation"]={"temperature":1}
            with self.assertRaises(Problem):
                flow.send(a,req)
            a.config["local"]["generation"]={}
            self.assertEqual(flow.send(a,req)["status"],"passed")
            self.assertEqual(flow.send(a,req)["status"],"passed")
            self.assertEqual(seen[-1],exact["payload"].encode())
            self.assertEqual(len(seen),2)
            result=json.loads(json.loads(seen[-1])["messages"][1]["content"])
            reference=result["evidence"][0]
            self.assertEqual(reference["source"]["sha256"],sha256(raw).hexdigest())
            self.assertIn("paragraph",reference)
            self.assertTrue(self.stage(a,key,"check")["passed"])
            self.assertEqual(self.stage(a,key,"archive_hash")["result"]["digest"],sha256(raw).hexdigest())
            self.assertFalse(self.stage(a,key,"collect")["operator_review"])
            with a.transaction() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM examples").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM memory").fetchone()[0],0)
                self.assertEqual(json.loads(db.execute("SELECT controls FROM runs WHERE id=?",(req["run"],)).fetchone()[0])["wire_sha256"],exact["sha256"])

    def test_validator_rejects_cycles_types_foreign_file_permissions_and_depth(self):
        a=self.app()
        key=self.create(a)
        spec=workspaces.report(a,key)["spec"]
        valid=example()
        self.assertEqual(compile_graph(valid,{},spec)[1]["lineage"],["expert","unit","direction","main"])
        cases=[]
        for changes in ({"needs":["check"]},{"inputs":["check"]},{"permissions":["network"]},{"op":"exec"}):
            plan=example()
            plan["nodes"][1].update(changes)
            cases.append(plan)
        cases.append(example(file=9001))
        plan=example()
        plan["groups"].append({"id":"inner","parent":"expert"})
        cases.append(plan)
        for plan in cases:
            with self.subTest(plan=plan),self.assertRaises(Problem):
                compile_graph(plan,{},spec)

    def test_manual_replanning_keeps_completed_prefix_and_rejects_old_consent(self):
        a=self.app()
        key=self.create(a)
        self.draft(a,key,example())
        self.stage(a,key,"data")
        req=self.request(key,"answer")
        self.permit(a,req)
        graph=example()
        graph["nodes"][1]["instruction"]="Выпиши только значение."
        result=flow.draft(a,{"id":key,"revision":workspaces.report(a,key)["revision"],"proposal":graph})
        self.assertEqual(flow.approve(a,{"id":key,**result})["retained"],["data"])
        with self.assertRaises(Problem):
            flow.send(a,req)
        with self.assertRaises(Problem):
            self.stage(a,key,"data",2)

    def test_blind_comparison_skips_false_condition_and_asks_operator(self):
        a=self.app()
        key=self.create(a)
        source=workspaces.upload(a,{"id":key,"name":"score.docx","content":b64encode(pack(fixture_parts())).decode()})["id"]
        self.draft(a,key,example(file=source,second=True))
        self.stage(a,key,"data")
        for stage,answer in (("answer","7"),("other","резерв")):
            req=self.request(key,stage)
            self.permit(a,req)
            with patch("academy.providers.invoke",return_value={"answer":{"value":answer,"citation":1},"usage":0}):
                flow.send(a,req)
        checked=self.stage(a,key,"check")
        self.assertFalse(checked["passed"])
        self.assertEqual(checked["grounded"],[True,True])
        self.assertIn("archive_hash",self.stage(a,key,"collect")["skipped"])

    def test_parallel_seats_and_isolated_subteam_stop(self):
        a=self.app({"local":profile("http://127.0.0.1:62120/v1")},parallel=2)
        key=self.create(a,("local",),max_parallel=2,max_calls=5)
        self.draft(a,key,example(second=True,third=True))
        self.stage(a,key,"data")
        one,two,three=[self.request(key,n,model="local") for n in ("answer","other","third")]
        for req in (one,two,three):
            self.permit(a,req)
        entered=threading.Barrier(3)
        release=threading.Event()
        stopped=threading.Event()
        def model(packet):
            entered.wait(5)
            node=packet["data"]["node"]
            while not release.wait(.01):
                if packet["cancel"].is_set():
                    stopped.set()
                    raise RuntimeError("cancel fixture")
            return {"answer":{"value":"7","citation":1},"usage":100}
        with patch("academy.providers.invoke",side_effect=model),ThreadPoolExecutor(2) as pool:
            first=pool.submit(flow.send,a,one)
            second=pool.submit(flow.send,a,two)
            try:
                entered.wait(5)
                with self.assertRaises(Problem) as limit:
                    flow.send(a,three)
                self.assertIn("установки",str(limit.exception))
                teams.stop(a,{"id":key,"group":"direction"})
                self.assertTrue(stopped.wait(3))
                self.assertEqual(first.result(3)["status"],"stopped")
            finally:
                release.set()
            self.assertEqual(second.result(3)["status"],"passed")

    def test_atomic_reserve_prevents_two_calls_spending_same_budget(self):
        a=self.app({"local":profile("http://127.0.0.1:62121/v1")},parallel=2)
        key=self.create(a,("local",),max_parallel=2,max_tokens=2600)
        self.draft(a,key,example(second=True))
        self.stage(a,key,"data")
        one,two=[self.request(key,n,model="local") for n in ("answer","other")]
        previews=[self.permit(a,r) for r in (one,two)]
        # Freeze the operator limit just above the larger single reservation.
        with a.transaction() as db:
            row=teams.find(db,key)
            row["spec"]["max_tokens"]=max(p["bytes"] for p in previews)+128+a.output
            db.execute("UPDATE teams SET spec=? WHERE id=?",(teams.encode(row["spec"]),key))
        entered,release=threading.Event(),threading.Event()
        def model(packet):
            entered.set()
            release.wait(5)
            return {"answer":{"value":"7","citation":1},"usage":None}
        with patch("academy.providers.invoke",side_effect=model),ThreadPoolExecutor(1) as pool:
            f=pool.submit(flow.send,a,one)
            try:
                self.assertTrue(entered.wait(4))
                with self.assertRaises(Problem) as exc:
                    flow.send(a,two)
                self.assertIn("Бюджет",str(exc.exception))
            finally:
                release.set()
            self.assertEqual(f.result(5)["status"],"passed")
        self.assertEqual(workspaces.report(a,key)["totals"]["calls"],1)

    def test_limits_apply_to_endpoint_account_model_task_and_ancestor(self):
        same="http://127.0.0.1:62125/v1"
        a=self.app({"local":profile(same), "alias":profile(same),
                    "cross":profile("http://127.0.0.2:62125/v1"), "separate":profile(
                        "http://127.0.0.3:62125/v1",account="another")},parallel=4)
        key=self.create(a,("local",),max_parallel=3)
        self.draft(a,key,example(second=True))
        self.stage(a,key,"data")
        req=self.request(key,"answer",model="local")
        self.permit(a,req)
        with patch("academy.providers.invoke",side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            flow.send(a,req)
        with a.transaction() as db:
            task=teams.find(db,key)
            graph=teams.nodes(db,key)
            def refuses(model,dimension,node=graph["other"]):
                with self.assertRaises(Problem) as issue:
                    admission.require(db,a,"dynamic",model,task,node)
                self.assertIn(dimension,str(issue.exception))
            admission.require(db,a,"dynamic","separate",task,graph["other"])
            with patch.dict(a.config["alias"]["parallel"],{"provider":1}):
                refuses("alias","provider")
            with patch.dict(a.config["cross"]["parallel"],{"account":1}):
                refuses("cross","account")
            with patch.dict(a.config["alias"]["parallel"],{"model":1}):
                refuses("alias","model")
            with patch.dict(task["spec"],{"max_parallel":1}):
                refuses("separate","поручения")
            node=graph["answer"]|{"group_caps":{"direction":1}}
            refuses("separate","команды",node)
            with patch.object(a,"parallel",1):
                refuses("separate","установки")
        a.recover()

    def test_http_503_escalation_and_429_pause_aliases(self):
        with http_fixture(lambda p:(503,None)) as (url,first),http_fixture(
                lambda p:(429,None),host="127.0.0.2") as (url2,second):
            a=self.app({"small":profile(url),"alias":profile(url),
                        "strong":profile(url2,capacity=2,account="other"),"strongalias":profile(url2,capacity=2,account="other")})
            key=self.create(a,("small","alias","strong"))
            self.draft(a,key,example())
            self.stage(a,key,"data")
            low=self.request(key,"answer",model="small")
            self.permit(a,low)
            self.assertEqual(flow.send(a,low)["status"],"error")
            with self.assertRaises(Problem):
                flow.preview(a,self.request(key,"answer",model="alias"))
            high=self.request(key,"answer",model="strong")
            self.permit(a,high)
            self.assertEqual(flow.send(a,high)["status"],"error")
            self.assertEqual(workspaces.report(a,key)["status"],"stopped")
            other=self.create(a,("strongalias",))
            self.draft(a,other,example())
            self.stage(a,other,"data")
            with self.assertRaises(Problem):
                flow.preview(a,self.request(other,"answer",model="strongalias"))
            self.assertEqual((len(first),len(second)),(1,1))

    def test_restart_unknown_outcome_preserves_reserved_request(self):
        a=self.app({"local":profile("http://127.0.0.1:62122/v1")})
        key=self.create(a,("local",))
        self.draft(a,key,example())
        self.stage(a,key,"data")
        req=self.request(key,"answer",model="local")
        self.permit(a,req)
        with patch("academy.providers.invoke",side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            flow.send(a,req)
        a=Academy(self.path,clock=self.clock)
        a.recover()
        self.assertEqual(flow.send(a,req)["status"],"interrupted")
        report=workspaces.report(a,key)
        self.assertEqual(report["totals"]["calls"],1)
        self.assertGreater(report["totals"]["tokens"],0)
        with self.assertRaises(Problem):
            flow.preview(a,self.request(key,"answer",model="local"))
