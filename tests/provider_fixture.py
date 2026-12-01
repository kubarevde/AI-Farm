"""Loopback HTTP emulators. Documented Gateway contracts only, invented model IDs."""
from contextlib import contextmanager
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import threading
from unittest.mock import patch

from academy import managed_transport, providers
from academy.curriculum import LESSONS, solve


class Fixture:
    def __init__(self,key,count=22):
        self.key=key
        self.models=[{"id":f"fixture/chat-{i:02}","object":"model","modalities":["text"],
                      "context_length":16000,"revision":"fixture-r1"} for i in range(count)]
        self.models.extend([{"id":"fixture/unclassified","object":"model"},
                            {"id":"fixture/image","architecture":{"input_modalities":["text"],"output_modalities":["image"]}},
                            {"id":"fixture/vision","modalities":["text","image"]}])
        self.requests=[]
        self.status=None
        self.actual=None
        self.redirect=None
        self.reply=None
        self.hold=None

    def send(self,handler,method):
        size=int(handler.headers.get("Content-Length",0))
        data=json.loads(handler.rfile.read(size)) if size else None
        authorized=handler.headers.get("Authorization")=="Bearer "+self.key
        self.requests.append((method,handler.path,authorized,data))
        status=self.status if authorized and self.status else 200 if authorized else 401
        if status==200 and method=="GET":
            packet={"object":"list","data":self.models}
        elif status==200 and method=="POST":
            if self.hold:
                self.hold()
            entered=json.loads(data["messages"][-1]["content"])
            if self.reply:
                answer=self.reply(entered)
            elif "input" in entered:
                role=next((k for k,v in LESSONS.items() if v[0]==entered["role"]),"planner")
                answer={"ids":solve(role,entered["input"]),"method":"Сверить обязательные требования"}
            else:
                answer={"value":"7","citation":1}
            packet={"model":self.actual or data["model"],"choices":[{"message":{"content":json.dumps(answer)}}],
                    "usage":{"total_tokens":130}}
        else:
            packet={"error":{"message":"provider side error"}}
        handler.send_response(status)
        if status in (429,503):
            handler.send_header("Retry-After","45")
        if self.redirect:
            handler.send_header("Location",self.redirect)
        handler.end_headers()
        try:
            handler.wfile.write(json.dumps(packet).encode())
        except BrokenPipeError:
            pass


@contextmanager
def fixtures(mapping):
    servers={}
    threads=[]
    original=providers.invoke
    for host,fixture in mapping.items():
        def factory(item):
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*args):
                    pass
                def do_POST(self):
                    item.send(self,"POST")
                def do_GET(self):
                    item.send(self,"GET")
            return Handler
        server=ThreadingHTTPServer(("127.0.0.1",0),factory(fixture))
        servers[host]=server
        thread=threading.Thread(target=server.serve_forever)
        threads.append(thread)
        thread.start()

    def loopback(host,*,timeout,context):
        return http.client.HTTPConnection("127.0.0.1",servers[host].server_port,timeout=timeout)

    def invoke(job):
        if not job["config"].get("managed"):
            return original(job)
        import urllib.error
        if job["cancel"].is_set():
            raise RuntimeError("cancel fixture")
        job=dict(job,api_key=providers.read_secret(job["config"]["key_file"]))
        try:
            return providers.call(job)
        except urllib.error.HTTPError as error:
            raise providers.Unavailable(error.code,providers.retry_delay(error.headers.get("Retry-After"))) from None
        except OSError:
            raise RuntimeError("fixture disconnected") from None

    try:
        # Only the test process swaps the transport connection. The app always
        # validates URL, response limits, authorization, catalog and exact model.
        with patch.object(managed_transport,"PinnedHTTPS",side_effect=loopback),patch.object(providers,"invoke",side_effect=invoke):
            yield
    finally:
        for server in servers.values():
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join()
