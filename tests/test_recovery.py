"""Проверка реального аварийного завершения процесса сервера на Linux."""
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from academy.curriculum import solve
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen


class Recovery(unittest.TestCase):
    def test_killed_server_preserves_reserve_and_manual_retry(self):
        received=threading.Event()
        release=threading.Event()
        calls=[]
        class Model(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append(1)
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if len(calls)==1:
                    received.set()
                    release.wait(8)
                    return
                task=json.loads(data["messages"][1]["content"])
                content=json.dumps({"ids":solve("planner",task["input"]),"method":"Сортировать по приоритету."})
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices":[{"message":{"content":content}}],"usage":{"total_tokens":33}}).encode())
            def log_message(self,*args): pass
        with tempfile.TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1",0),Model) as model:
            threading.Thread(target=model.serve_forever,daemon=True).start()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            base=f"http://127.0.0.1:{port}"
            # Выбираем локальную зону, в которой сейчас полдень, независимо от времени CI.
            shift=(12-datetime.now(timezone.utc).hour+12)%24-12
            zone="UTC" if shift==0 else f"Etc/GMT{-shift:+d}"
            env=dict(os.environ,ACADEMY_API_URL=f"http://127.0.0.1:{model.server_port}",ACADEMY_MODEL="local",
                     ACADEMY_TZ=zone,ACADEMY_PROVIDERS="{}",ACADEMY_TIMEOUT="20")
            def launch():
                proc=subprocess.Popen([sys.executable,"-m","academy","--port",str(port),"--data",directory],
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
                for _ in range(100):
                    try:
                        with urlopen(base+"/health",timeout=.2): return proc
                    except OSError: time.sleep(.02)
                proc.kill()
                proc.wait()
                self.fail("Сервис не запустился")
            def post(data):
                req=Request(base+"/api/runs",data=json.dumps(data).encode(),headers={"Content-Type":"application/json","X-Academy-Request":"manual"})
                with urlopen(req,timeout=8) as r: return json.load(r)
            key=str(uuid.uuid4())
            payload={"id":key,"role":"planner","model":"api","mode":"practice"}
            def submit():
                try: post(payload)
                except OSError: pass
            proc=launch()
            try:
                client=threading.Thread(target=submit)
                client.start()
                self.assertTrue(received.wait(4))
                proc.send_signal(signal.SIGKILL)
                proc.wait(timeout=3)
                client.join(timeout=3)
                release.set()
                proc=launch()
                with urlopen(base+"/api/runs/"+key) as r: record=json.load(r)
                self.assertEqual(record["status"],"interrupted")
                self.assertGreater(record["units"],0)
                self.assertEqual(post(payload)["status"],"interrupted")
                self.assertEqual(len(calls),1)
                retried=post(dict(payload,id=str(uuid.uuid4()),retry_of=key))
                self.assertEqual(retried["status"],"passed")
                with urlopen(base+"/api/runs/"+retried["id"]) as r: replay=json.load(r)
                self.assertEqual(replay["payload"],record["payload"])
                self.assertEqual(len(calls),2)
                with sqlite3.connect(Path(directory)/"academy.sqlite3") as db:
                    self.assertEqual(db.execute("pragma integrity_check").fetchone()[0],"ok")
            finally:
                release.set()
                proc.terminate()
                proc.wait(timeout=3)
                model.shutdown()
