"""Loopback-only storage benchmark, with an optional 1 GiB / 500-file boundary run."""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

MIB=1024**2
BLOCK=1024**2


class Generated:
    def __init__(self,index,size):
        self.remaining=size
        self.content=hashlib.sha256(str(index).encode()).digest()*(BLOCK//32)

    def read(self,n):
        n=min(n,self.remaining,BLOCK)
        self.remaining-=n
        return self.content[:n]


def benchmark(full):
    env=os.environ | {
        "ACADEMY_API_URL":"","ACADEMY_MODEL":"","ACADEMY_PROVIDERS":"{}",
        "ACADEMY_STORAGE_FILE_MIB":"100","ACADEMY_STORAGE_FILE_COUNT":"500",
        "ACADEMY_STORAGE_SOURCES_MIB":"1024","ACADEMY_STORAGE_WORKSPACE_MIB":"5120",
        "ACADEMY_STORAGE_TOTAL_MIB":"51200"
    }
    sizes=[100*MIB]*10+[4096]*489+[24*MIB-4096*489] if full else [8*MIB,4096]
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        if shutil.disk_usage(root).free<sum(sizes)+256*MIB:
            raise RuntimeError("Not enough disk for the requested benchmark")
        proc=subprocess.Popen([sys.executable,"-m","academy","--data",td,"--port","0","--require-auth"],
                              stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,text=True)
        peak={"server_rss_kib":0,"wal_peak_bytes":0}
        stop=threading.Event()

        def sample():
            def rss(pid):
                try:
                    row=next(l for l in Path(f"/proc/{pid}/status").read_text().splitlines() if l.startswith("VmHWM:"))
                    return int(row.split()[1])
                except (OSError,StopIteration):
                    return 0
            while not stop.wait(.015):
                peak["server_rss_kib"]=max(peak["server_rss_kib"],rss(proc.pid))
                try:
                    wal=(root/"academy.sqlite3-wal").stat().st_size
                    peak["wal_peak_bytes"]=max(peak["wal_peak_bytes"],wal)
                except FileNotFoundError:
                    pass


        monitor=threading.Thread(target=sample)
        monitor.start()
        try:
            port=int(proc.stdout.readline().strip().rsplit(":",1)[1])
            token="Basic "+base64.b64encode(b"operator:"+(root/".panel-password").read_bytes()).decode()
            job=str(uuid4())

            def call(path, *, method="GET", headers=None, body=None, expected=200, auth=True, streaming=False):
                h={"X-Academy-Request":"manual"} | (headers or {})
                if auth:
                    h["Authorization"]=token
                with_connection=http.client.HTTPConnection("127.0.0.1",port,timeout=60)
                try:
                    with_connection.request(method,path,body,h)
                    reply=with_connection.getresponse()
                    if reply.status!=expected:
                        raise AssertionError((path,reply.status,reply.read(4096)))
                    if streaming:
                        digest=hashlib.sha256()
                        size=0
                        while chunk:=reply.read(BLOCK):
                            digest.update(chunk)
                            size+=len(chunk)
                        return size,digest.hexdigest()
                    return json.loads(reply.read()) if reply.getheader("Content-Type","").startswith("application/json") else None
                finally:
                    with_connection.close()

            def post(path,value,expected=200):
                return call(path,method="POST",body=json.dumps(value),headers={"Content-Type":"application/json"},expected=expected)

            def upload(index,size,expected=200):
                return call("/api/workspaces/upload-file",method="POST",body=Generated(index,size),headers={
                    "Content-Length":str(size),"Content-Type":"application/octet-stream",
                    "X-Workspace-Id":job,"X-Workspace-Filename":f"file-{index}.dat"},expected=expected)

            call("/api/state",auth=False,expected=401)
            call("/api/workspaces/upload-file",method="POST",body=b"",headers={
                "Content-Type":"application/octet-stream"},auth=False,expected=401)
            post("/api/workspaces",{"id":job,"goal":"Проверить большой файл","max_seconds":1200})
            started=time.monotonic()
            ids=[upload(index,size)["id"] for index,size in enumerate(sizes)]
            up=time.monotonic()-started
            if full:
                # Reject without consuming a second large payload at the cap.
                call("/api/workspaces/upload-file",method="POST",body=b"",headers={
                    "Content-Length":"0","Content-Type":"application/octet-stream",
                    "X-Workspace-Id":job,"X-Workspace-Filename":"too many"},expected=413)
            first=f"/api/workspaces/{job}/sources/{ids[0]}"
            call(first,auth=False,expected=401)
            started=time.monotonic()
            size,digest=call(first,streaming=True)
            down=time.monotonic()-started
            expected=hashlib.sha256()
            src=Generated(0,sizes[0])
            while chunk:=src.read(BLOCK):
                expected.update(chunk)
            assert size==sizes[0] and digest==expected.hexdigest()
            post("/api/workspaces/plan",{"id":job,"tool":"checksum","files":[ids[0]]})
            view=lambda:call("/api/workspaces/"+job)
            post("/api/workspaces/approve",{"id":job,"revision":view()["revision"]})
            started=time.monotonic()
            worker_rss=[]
            for node in ("analyze","apply","verify","export"):
                result=post("/api/workspaces/step",{"id":job,"revision":view()["revision"],"node":node})
                assert result["status"]=="done",result
                worker_rss.append(result["result"]["resources"]["peak_rss_kib"])
            tasks=time.monotonic()-started
            files=view()["files"]
            assert len([f for f in files if f["kind"]=="source"])==len(sizes)
            object_dir=root/"workspace-storage/objects"
            data={"sources":len(sizes),"bytes":sum(sizes),"largest_bytes":max(sizes),
                  "upload_seconds":round(up,3),"download_seconds":round(down,3),"stage_seconds":round(tasks,3),
                  "object_bytes":sum(p.stat().st_size for p in object_dir.iterdir()),
                  "object_allocated_bytes":sum(p.stat().st_blocks*512 for p in object_dir.iterdir()),
                  "worker_rss_kib":max(worker_rss),
                  "database_bytes":(root/"academy.sqlite3").stat().st_size}
            return data | peak
        finally:
            stop.set()
            monitor.join(2)
            proc.terminate()
            proc.wait(timeout=10)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full",action="store_true")
    print(json.dumps(benchmark(parser.parse_args().full),indent=2))
