from datetime import datetime, timezone
from io import BytesIO
import subprocess
import sys
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from academy import storage_admin, teams, workspaces
from academy.core import Academy, Problem
from academy.storage import CHUNK, MIB, Storage, stream_file


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.parent=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder=self.parent/"live"
        self.a=Academy(self.folder)

    def start(self,a=None):
        a=a or self.a
        key=str(uuid4())
        workspaces.create(a,{"id":key,"goal":"Проверить документ"})
        return key

    def send(self,key,data=b"abc",name="data.txt"):
        return workspaces.upload_stream(self.a,key,name,len(data),BytesIO(data))["id"]

    def stage_args(self,key,node):
        return {"id":key,"node":node,"revision":workspaces.report(self.a,key)["revision"]}

    def prepare(self,key,fid):
        workspaces.plan(self.a,{"id":key,"tool":"checksum","files":[fid]})
        workspaces.approve(self.a,self.stage_args(key,"analyze"))

    def test_stream_and_immutable_deduplication(self):
        class Bounded(BytesIO):
            def read(self,n):
                if not 0<n<=CHUNK:
                    raise AssertionError("unbounded read")
                return super().read(n)
            read1=read
        key=self.start()
        source=b"r"*(2*MIB+5)
        fid=workspaces.upload_stream(self.a,key,"a.txt",len(source),Bounded(source))["id"]
        self.assertEqual(self.send(key,source,"a.txt"),fid)
        self.send(key,source,"b.txt")
        self.assertEqual(len(list(self.a.storage.objects.iterdir())),1)
        with workspaces.download(self.a,key,fid,source=True) as (_,stream):
            self.assertEqual(stream.read(),source)
        with self.a.transaction() as db:
            self.assertNotIn("content",{r[1] for r in db.execute("PRAGMA table_info(workspace_files)")})
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM workspace_files WHERE id=?",(fid,))

    def test_short_stream_and_quota_reject_without_artifacts(self):
        key=self.start()
        with self.assertRaises(Problem):
            workspaces.upload_stream(self.a,key,"broken",100,BytesIO(b"short"))
        with patch.object(self.a.storage,"min_free",10**20),self.assertRaises(Problem) as failure:
            self.send(key)
        self.assertEqual(failure.exception.status,507)
        with patch.object(self.a.storage,"count_limit",1):
            self.send(key)
            with self.assertRaises(Problem):
                self.send(key,b"x","another")
        self.assertEqual(len(list(self.a.storage.objects.iterdir())),1)
        self.assertFalse(list(self.a.storage.staging.iterdir()))

    def test_file_tampering_symlink_and_cross_workspace(self):
        key=self.start()
        fid=self.send(key)
        other=self.start()
        with self.assertRaises(Problem),workspaces.download(self.a,other,fid,source=True):
            self.fail("cross workspace download")
        obj=next(self.a.storage.objects.iterdir())
        obj.chmod(0o600)
        obj.write_bytes(b"bad")
        with self.assertRaises(Problem),workspaces.download(self.a,key,fid,source=True):
            self.fail("tampered bytes")
        obj.unlink()
        obj.symlink_to("/etc/passwd")
        with self.assertRaises(Problem),workspaces.download(self.a,key,fid,source=True):
            self.fail("symlink followed")

    def test_recover_published_orphan_and_uncommitted_stage(self):
        key=self.start()
        fid=self.send(key)
        self.prepare(key,fid)
        workspaces.claim(self.a,key,"analyze",self.stage_args(key,"analyze")["revision"])
        lingering=self.a.storage.staging/"item-interrupted"
        lingering.mkdir()
        obj=stream_file(BytesIO(b"orphan"),6,lingering/"uncommitted")
        with self.a.storage.guard():
            self.a.storage.publish(obj)
        self.a=Academy(self.folder)
        self.a.recover()
        self.assertFalse(lingering.exists())
        self.assertFalse(self.a.storage.path(obj.sha256).exists())
        self.assertTrue(next(n for n in workspaces.report(self.a,key)["nodes"] if n["id"]=="analyze")["ready"])
        for stage in ("analyze","apply","verify","export"):
            self.assertEqual(workspaces.step(self.a,self.stage_args(key,stage))["status"],"done")

    def test_stage_allows_concurrent_sqlite_writer_and_stop(self):
        key=self.start()
        fid=self.send(key)
        self.prepare(key,fid)
        entered,release=threading.Event(),threading.Event()
        result=[]
        def wait(*args):
            entered.set()
            if not release.wait(5):
                raise AssertionError("database was blocked by the worker")
            return {},{},None
        with patch("academy.workspace_process.run",side_effect=wait):
            thread=threading.Thread(target=lambda:result.append(workspaces.step(self.a,self.stage_args(key,"analyze"))))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.start()
                workspaces.stop(self.a,{"id":key})
            finally:
                release.set()
                thread.join(6)
        self.assertEqual(result[0]["status"],"cancelled")

    def new_legacy(self):
        folder=self.parent/"legacy"
        with patch("academy.storage.migrate"),patch("academy.bundle_control.migrate"),patch("academy.orchestration.migrate"),patch("academy.api_manager.migrate"),patch("academy.control_center.migrate"):
            old=Academy(folder)
        key=self.start(old)
        import hashlib
        with old.transaction() as db:
            for index,data in enumerate((b"source",b"output"),1):
                db.execute("INSERT INTO workspace_files VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (index,key,"source" if index==1 else "working",f"{index}.txt",index,
                            None if index==1 else 1,len(data),hashlib.sha256(data).hexdigest(),
                            datetime.now(timezone.utc).isoformat(),data))
        return folder,key

    def test_legacy_migration_failure_retry_and_rollback(self):
        old,key=self.new_legacy()
        original=self.parent/"legacy.tar"
        self.assertEqual(storage_admin.backup(old,original),(8,0))
        publish=Storage.publish
        def crash(storage,item):
            publish(storage,item)
            raise RuntimeError("simulated failure after object publication")
        with patch.object(Storage,"publish",crash),self.assertRaises(RuntimeError):
            Academy(old)
        with sqlite3.connect(old/"academy.sqlite3") as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],8)
            self.assertEqual(db.execute("SELECT content FROM workspace_files ORDER BY id").fetchall(),[(b"source",),(b"output",)])
        migrated=Academy(old)
        migrated.recover()
        with workspaces.download(migrated,key,1,source=True) as (_,stream):
            self.assertEqual(stream.read(),b"source")
        with sqlite3.connect(old/"academy.sqlite3") as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
            self.assertEqual(db.execute("SELECT source FROM workspace_files WHERE id=2").fetchone()[0],1)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        rollback=self.parent/"rollback"
        self.assertEqual(storage_admin.restore(original,rollback),(8,0))
        with sqlite3.connect(rollback/"academy.sqlite3") as db:
            self.assertEqual(db.execute("SELECT content FROM workspace_files WHERE id=2").fetchone()[0],b"output")

    def test_backup_restore_and_reject_corruption(self):
        key=self.start()
        fid=self.send(key,b"payload")
        self.prepare(key,fid)
        for stage in ("analyze","apply","verify","export"):
            self.assertEqual(workspaces.step(self.a,self.stage_args(key,stage))["status"],"done")
        snap=self.parent/"live.tar"
        schema,count=storage_admin.backup(self.folder,snap)
        self.assertEqual((schema,count),(13,4))
        dst=self.parent/"restore"
        self.assertEqual(storage_admin.restore(snap,dst),(schema,count))
        copy=Academy(dst)
        copy.recover()
        view=workspaces.report(copy,key)
        archive=next(f for f in view["files"] if f["kind"]=="archive")
        with workspaces.download(copy,key,archive["id"]) as (_,stream):
            self.assertTrue(stream.read(4).startswith(b"PK"))
        import tarfile
        with tarfile.open(snap) as tf:
            entry=next(e for e in tf if e.name.startswith("objects/"))
        with snap.open("r+b") as stream:
            stream.seek(entry.offset_data)
            stream.write(b"!")
        bad=self.parent/"corrupt"
        with self.assertRaises(Problem):
            storage_admin.restore(snap,bad)
        self.assertFalse(bad.exists())


    def test_process_exit_after_publish_and_before_metadata_commit(self):
        key=self.start()
        program="""from io import BytesIO
import os,sys
from academy.core import Academy
from academy.storage import Storage
from academy.workspaces import upload_stream
publish=Storage.publish
def crash(storage,item):
    publish(storage,item)
    os._exit(79)
Storage.publish=crash
upload_stream(Academy(sys.argv[1]),sys.argv[2],"interrupted.txt",5,BytesIO(b"crash"))
"""
        proc=subprocess.run([sys.executable,"-c",program,str(self.folder),key],check=False)
        self.assertEqual(proc.returncode,79)
        self.assertEqual(len(list(self.a.storage.objects.iterdir())),1)
        self.a.recover()
        self.assertFalse(workspaces.report(self.a,key)["files"])
        self.assertFalse(list(self.a.storage.objects.iterdir()))
        self.assertFalse(list(self.a.storage.staging.iterdir()))
        self.send(key,b"crash","interrupted.txt")

    def test_isolated_unpack_and_export_of_40_documents(self):
        from zipfile import ZipFile
        from test_workspaces import fixture_parts
        from academy.workspace_formats import pack
        key=self.start()
        doc=pack(fixture_parts())
        sources={f"document-{index:02}.docx":doc for index in range(40)}
        fid=self.send(key,pack(sources),"collection.zip")
        workspaces.plan(self.a,{"id":key,"tool":"zip_unpack","files":[fid]})
        workspaces.approve(self.a,self.stage_args(key,"analyze"))
        for stage in ("analyze","apply","verify","export"):
            result=workspaces.step(self.a,self.stage_args(key,stage))
            self.assertEqual(result["status"],"done",result)
        item=next(f for f in workspaces.report(self.a,key)["files"] if f["kind"]=="archive")
        with workspaces.download(self.a,key,item["id"]) as (_,stream), ZipFile(stream) as archive:
            for name,content in sources.items():
                self.assertEqual(archive.read("results/"+name),content)
