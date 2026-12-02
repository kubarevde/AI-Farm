from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from academy import api_manager as manager, managed_transport, orchestration, workspaces
from academy.core import Academy, Problem
from academy.storage_admin import backup
from provider_fixture import Fixture,fixtures
from test_orchestration import example

KEY="fixture-credential-value"
KEY2="rotated-fixture-credential"


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now=datetime(2026,12,1,12,tzinfo=timezone.utc)
        self.enterContext(patch.dict(os.environ,{"ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_PROVIDERS":"{}",
                                                "ACADEMY_DYNAMIC_PARALLEL":"2","ACADEMY_SECRETS_DIR":str(self.root/"secrets")}))
        self.a=Academy(self.root/"data",clock=lambda:self.now)

    def add(self,url="https://models.first.example/v1",**kw):
        raw={"label":"First","url":url,"key":KEY,"settings":{"billing":"subscription","catalog_allowed":True,
            "use_allowed":True,"terms":"Разрешено на локальном стенде","scenarios":["academy","orchestration","router"],"parallel":2}}
        return manager.save(self.a,raw|kw)["id"]

    def profile(self,id,name="fixture/chat-00"):
        return next(m for m in manager.catalog(self.a,id)["models"] if m["external"]==name)

    def allow(self,id,name="fixture/chat-00",**metadata):
        profile=self.profile(id,name)
        if metadata:
            manager.model_edit(self.a,{"id":id,"model":profile["id"],"metadata":metadata})
        manager.models_edit(self.a,{"id":id,"models":[profile["id"]],"allowed":True})
        return profile["id"]

    def call(self,model,**more):
        request={"id":str(uuid4()),"mode":"diagnostic","role":"planner","model":model,"project":"Пилот"}|more
        return self.a.run(request)

    def field(self,id):
        return next(p for p in manager.summary(self.a)["providers"] if p["id"]==id)

    def test_preset_add_and_secrets_never_in_public_or_backup(self):
        id=self.add(preset="reformboss")
        public=json.dumps(manager.summary(self.a),ensure_ascii=False)
        self.assertIn("https://api.reformboss.com/v1",public)
        self.assertNotIn(KEY,public)
        path=next((self.root/"secrets").iterdir())
        self.assertEqual(path.stat().st_mode&0o777,0o400)
        self.assertEqual((self.root/"secrets").stat().st_mode&0o777,0o700)
        self.assertEqual(path.read_text(),KEY)
        out=self.root/"backup.tar"
        self.assertEqual(backup(self.root/"data",out),(13,0))
        self.assertNotIn(KEY.encode(),out.read_bytes())
        manager.toggle(self.a,{"id":id,"action":"revoke"})
        self.assertFalse(path.exists())
        self.assertFalse(self.field(id)["has_key"])

    def test_catalog_accepts_valid_rows_and_keeps_unseen_models_on_partial_reply(self):
        fixture=Fixture(KEY)
        with fixtures({"models.first.example":fixture}):
            id=self.add()
            manager.refresh(self.a,{"id":id})
            self.allow(id,"fixture/chat-00")
            self.allow(id,"fixture/chat-01")
            model=fixture.models[0]
            fixture.models=[model,{"id":"invalid id"},model|{"context_length":8000},
                            {"id":"fixture/new-model"},None]
            self.now+=timedelta(seconds=61)
            result=manager.refresh(self.a,{"id":id})
            self.assertEqual((result["status"],result["count"],result["skipped"]),("catalog_partial",1,4))
            self.assertFalse(self.profile(id,"fixture/chat-00")["usable"])
            self.assertTrue(self.profile(id,"fixture/chat-01")["usable"])
            self.assertFalse(self.profile(id,"fixture/new-model")["allowed"])
            message=manager.catalog(self.a,id)["events"][0]["detail"]
            self.assertIn("Пропущено записей: 4",message)
            self.assertNotIn("invalid id",message)
            fixture.models=[{"id":"invalid id"}]
            self.now+=timedelta(seconds=61)
            self.assertEqual(manager.refresh(self.a,{"id":id})["status"],"catalog_invalid_entries")
            self.assertTrue(self.profile(id,"fixture/chat-01")["allowed"])
            fixture.models=[model]
            self.now+=timedelta(seconds=121)
            self.assertEqual(manager.refresh(self.a,{"id":id})["status"],"catalog_ready")
            self.assertFalse(self.profile(id,"fixture/chat-00")["allowed"])
            self.assertEqual(self.profile(id,"fixture/chat-01")["presence"],"missing")

    def test_two_catalogs_identity_duplicates_unknown_revisions_and_reconnect(self):
        first,second=Fixture(KEY),Fixture(KEY,20)
        first.models.append(first.models[0].copy())
        with fixtures({"models.first.example":first,"gateway.second.example":second}):
            one=self.add()
            another=self.add("https://gateway.second.example/v1")
            self.assertEqual(manager.refresh(self.a,{"id":one})["count"],25)
            self.assertEqual(manager.refresh(self.a,{"id":another})["count"],23)
            self.assertEqual(first.requests[0][:3],("GET","/v1/models",True))
            lead=self.profile(one)
            self.assertNotEqual(lead["id"],self.profile(another)["id"])
            self.assertFalse(lead["allowed"])
            unknown=self.profile(one,"fixture/unclassified")
            self.assertEqual(unknown["catalog"]["kind"],"unknown")
            self.assertNotIn("context",unknown["catalog"])
            self.assertEqual(self.profile(one,"fixture/image")["catalog"]["kind"],"specialized")
            self.assertEqual(self.profile(one,"fixture/vision")["catalog"]["kind"],"multimodal")
            alias=self.allow(one)
            self.assertEqual(self.call(alias)["status"],"passed")
            self.assertEqual(first.requests[-1][1],"/v1/chat/completions")
            self.assertTrue(self.profile(one)["usable"])
            with self.assertRaises(Problem):
                manager.refresh(self.a,{"id":one})
            self.now+=timedelta(seconds=61)
            first.models=[m for m in first.models if m["id"]!="fixture/chat-02"]
            first.models=[m|{"revision":"fixture-r2"} if m["id"]=="fixture/chat-00" else m for m in first.models]
            first.models.append({"id":"fixture/new-model"})
            manager.refresh(self.a,{"id":one})
            self.assertFalse(self.profile(one)["allowed"])
            self.assertEqual(self.profile(one)["health"],"not_verified")
            self.assertEqual(self.profile(one,"fixture/chat-02")["presence"],"missing")
            model=self.profile(one,"fixture/new-model")
            self.assertFalse(model["allowed"])
            manager.toggle(self.a,{"id":one,"action":"disable"})
            manager.toggle(self.a,{"id":one,"action":"enable"})
            self.assertEqual(self.profile(one)["id"],alias)

    def test_rotation_and_failed_revision_diagnostics_keep_history(self):
        fixture=Fixture(KEY)
        with fixtures({"models.first.example":fixture}):
            id=self.add()
            manager.refresh(self.a,{"id":id})
            model=self.allow(id)
            quick=manager.diagnostic_prepare(self.a,{"model":model})
            standard=manager.diagnostic_prepare(self.a,{"model":model,"depth":"standard"})
            deep=manager.diagnostic_prepare(self.a,{"model":model,"depth":"deep"})
            self.assertEqual([quick["calls"],standard["calls"]],[2,6])
            self.assertGreater(deep["calls"],standard["calls"])
            self.assertEqual(len(fixture.requests),1)
            step={"id":quick["id"],"index":0}
            self.assertEqual(manager.diagnostic_step(self.a,step)["status"],"passed")
            self.assertEqual(manager.diagnostic_step(self.a,step)["status"],"passed")
            self.assertEqual(len(fixture.requests),2)
            before=set((self.root/"secrets").iterdir())
            manager.save(self.a,{"id":id,"rev":self.field(id)["rev"],"key":KEY2})
            fixture.key=KEY2
            after=set((self.root/"secrets").iterdir())
            self.assertFalse(before&after)
            self.assertEqual(self.call(model)["status"],"passed")
            manager.model_edit(self.a,{"id":id,"model":model,"metadata":{"revision":"fixture-r3"}})
            with self.assertRaises(Problem):
                manager.diagnostic_step(self.a,{"id":quick["id"],"index":1})
            self.assertEqual(self.profile(id)["id"],model)
            self.assertEqual(len(self.profile(id)["history"]),2)

    def test_managed_error_taxonomy_pause_and_reselection_on_two_gateways(self):
        first,second=Fixture(KEY),Fixture(KEY)
        with fixtures({"models.first.example":first,"gateway.second.example":second}):
            one=self.add()
            two=self.add("https://gateway.second.example/v1")
            for id in (one,two):
                manager.refresh(self.a,{"id":id})
            low=self.allow(one,capacity_rank=1,cost_rank=1)
            high=self.allow(two,capacity_rank=2,cost_rank=2)
            key=str(uuid4())
            workspaces.create(self.a,{"id":key,"workflow":"dynamic","goal":"Значение 7","explore":True,
                "auto_models":True,"routing":"cost","max_calls":3})
            draft=orchestration.draft(self.a,{"id":key,"revision":0,"proposal":example()})
            orchestration.approve(self.a,{"id":key,**draft})
            orchestration.local(self.a,{"id":key,"version":1,"node":"data"})
            chooser=lambda:next(n for n in workspaces.report(self.a,key)["nodes"] if n["id"]=="answer")
            self.assertEqual(chooser()["options"][0][0],low)
            def send(model,status):
                request={"id":key,"version":1,"node":"answer","model":model,"run":str(uuid4())}
                p=orchestration.preview(self.a,request)
                orchestration.consent(self.a,request|{"digest":p["digest"]})
                return orchestration.send(self.a,request)["status"]
            first.status=503
            self.assertEqual(send(low,503),"error")
            self.assertEqual(chooser()["options"][0][0],high)
            self.assertEqual(send(high,200),"passed")
            self.now+=timedelta(seconds=46)
            for status,reason in ((400,"invalid_request"),(401,"authorization"),(402,"insufficient_quota"),
                (403,"access_denied"),(413,"request_too_large"),(429,"rate_limit"),(504,"unknown_outcome")):
                first.status=status
                self.assertEqual(self.call(low)["status"],"error",status)
                before=len(first.requests)
                self.assertEqual(self.profile(one)["health"],reason)
                if status in (401,402,403,429,504):
                    with self.assertRaises(Problem):
                        self.call(low)
                    self.assertEqual(len(first.requests),before)
                if status in (401,402,403,504):
                    manager.toggle(self.a,{"id":one,"action":"acknowledge"})
                self.now+=timedelta(seconds=46)

    def test_response_mismatch_and_echo_do_not_enter_run_payload(self):
        fixture=Fixture(KEY)
        with fixtures({"models.first.example":fixture}):
            one=self.add()
            manager.refresh(self.a,{"id":one})
            model=self.allow(one)
            fixture.actual="fixture/different"
            result=self.call(model)
            self.assertEqual(result["status"],"error")
            self.assertEqual(self.field(one)["blocked"],"response_model_mismatch")
            manager.toggle(self.a,{"id":one,"action":"acknowledge"})
            fixture.actual=None
            fixture.reply=lambda _:{"ids":[],"message":KEY}
            result=self.call(model)
            self.assertEqual(result["status"],"error")
            self.assertEqual(self.profile(one)["health"],"invalid_response")
            self.assertNotIn(KEY,json.dumps(self.a.run_detail(result["id"])))

    def test_account_reservation_is_atomic_and_disable_stops_active(self):
        fixture=Fixture(KEY)
        with fixtures({"models.first.example":fixture}):
            id=self.add(settings={"billing":"subscription","catalog_allowed":True,"use_allowed":True,
                "terms":"Условия локальной фикстуры","scenarios":["orchestration"],"daily_calls":1,"parallel":2})
            manager.refresh(self.a,{"id":id})
            model=self.allow(id)
            key=str(uuid4())
            workspaces.create(self.a,{"id":key,"workflow":"dynamic","goal":"Значение 7","explore":True,
                "models":[model],"max_parallel":2})
            draft=orchestration.draft(self.a,{"id":key,"revision":0,"proposal":example(second=True)})
            orchestration.approve(self.a,{"id":key,**draft})
            orchestration.local(self.a,{"id":key,"version":1,"node":"data"})
            reqs=[{"id":key,"version":1,"node":node,"model":model,"run":str(uuid4())} for node in ("answer","other")]
            for req in reqs:
                view=orchestration.preview(self.a,req)
                orchestration.consent(self.a,req|{"digest":view["digest"]})
            arrived,release=threading.Event(),threading.Event()
            def hold():
                arrived.set()
                release.wait(5)
            fixture.hold=hold
            with ThreadPoolExecutor(1) as pool:
                f=pool.submit(orchestration.send,self.a,reqs[0])
                try:
                    self.assertTrue(arrived.wait(3))
                    with self.assertRaises(Problem):
                        orchestration.send(self.a,reqs[1])
                    manager.toggle(self.a,{"id":id,"action":"disable"})
                finally:
                    release.set()
                self.assertEqual(f.result(5)["status"],"stopped")
            self.assertEqual(self.field(id)["usage"]["day"]["calls"],1)
            self.assertEqual(self.field(id)["blocked"],"unknown_outcome")

    def test_metered_limit_uses_reserved_cost_and_month_in_shared_ledger(self):
        fixture=Fixture(KEY)
        with fixtures({"models.first.example":fixture}):
            id=self.add(settings={"billing":"token","catalog_allowed":True,"use_allowed":True,
                "terms":"Оплата только на фикстуре","scenarios":["academy"],"daily_usd_micro":1,"monthly_usd_micro":1})
            manager.refresh(self.a,{"id":id})
            alias=self.allow(id)
            self.assertFalse(self.profile(id)["usable"])
            manager.model_edit(self.a,{"id":id,"model":alias,"metadata":{
                "input_usd_micro_per_million":25000,"output_usd_micro_per_million":25000}})
            with self.assertRaises(Problem):
                self.call(alias)
            self.assertEqual(len(fixture.requests),1)
            manager.save(self.a,{"id":id,"rev":self.field(id)["rev"],
                                "settings":{"daily_usd_micro":10000,"monthly_usd_micro":10000}})
            self.assertEqual(self.call(alias)["status"],"passed")
            billed=self.field(id)["usage"]["day"]
            self.assertEqual(billed["reported_tokens"],130)
            self.assertGreater(billed["reserved_micro"],0)
            manager.save(self.a,{"id":id,"rev":self.field(id)["rev"],
                                "settings":{"monthly_usd_micro":billed["reserved_micro"]}})
            self.now+=timedelta(days=1)
            with self.assertRaises(Problem):
                self.call(alias)
            self.assertEqual(len(fixture.requests),2)

    def test_restart_unknown_pauses_account_and_retains_reserve(self):
        fixture=Fixture(KEY)
        with fixtures({"models.first.example":fixture}):
            id=self.add()
            manager.refresh(self.a,{"id":id})
            model=self.allow(id)
            rid=str(uuid4())
            with patch("academy.providers.invoke",side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
                self.call(model,id=rid)
            self.a=Academy(self.root/"data",clock=lambda:self.now)
            self.a.recover()
            self.assertEqual(self.field(id)["blocked"],"unknown_outcome")
            self.assertEqual(self.call(model,id=rid)["status"],"interrupted")
            self.assertEqual(self.field(id)["usage"]["day"]["uncertain_calls"],1)
            self.assertFalse(self.profile(id)["usable"])
            self.assertEqual(len(fixture.requests),1)

    def test_ssrf_pinned_dns_and_redirects(self):
        for url in ("http://models.example/v1","https://127.0.0.1/v1","https://user@api.example/v1",
                    "https://api.example:444/v1","https://metadata.google.internal/v1","https://api.example/v1/v1",
                    "https://api.example/v1/models"):
            with self.subTest(url=url),self.assertRaises(Problem):
                managed_transport.base_url(url)
        address=lambda ip:(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,"",(ip,443))
        with patch("academy.managed_transport.socket.getaddrinfo",return_value=[address("1.1.1.1"),address("169.254.169.254")]),patch(
                "academy.managed_transport.socket.socket") as connect:
            with self.assertRaises(OSError):
                managed_transport.PinnedHTTPS("models.example").connect()
            connect.assert_not_called()
        fixture=Fixture(KEY)
        fixture.status=302
        fixture.redirect="http://169.254.169.254/metadata"
        with fixtures({"models.first.example":fixture}):
            id=self.add()
            self.assertEqual(manager.refresh(self.a,{"id":id})["status"],"http_error")
            self.assertEqual(len(fixture.requests),1)
