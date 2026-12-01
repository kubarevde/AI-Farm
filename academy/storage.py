"""Private content-addressed workspace storage. SQLite commits only references."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
import time

from .management import Problem

MIB = 1024**2
GIB = 1024*MIB
CHUNK = MIB
DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class File:
    path: Path
    size: int
    sha256: str


def setting(name, default, low, high):
    value = int(os.getenv("ACADEMY_STORAGE_"+name, default))
    if not low <= value <= high:
        raise ValueError(f"ACADEMY_STORAGE_{name} вне диапазона {low}–{high}.")
    return value


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def stream_file(stream, size, target, *, deadline=None):
    """Write exactly size bytes with bounded allocation and compute the digest."""
    h = hashlib.sha256()
    remaining = size
    read=getattr(stream,"read1",stream.read)
    with target.open("xb") as out:
        while remaining:
            if deadline is not None and time.monotonic() >= deadline:
                raise Problem("Истекло время передачи файла.",408)
            chunk = read(min(CHUNK,remaining))
            if not chunk:
                raise Problem("Передача файла прервана.")
            out.write(chunk)
            h.update(chunk)
            remaining -= len(chunk)
        out.flush()
        os.fchmod(out.fileno(),0o400)
        os.fsync(out.fileno())
    return File(target,size,h.hexdigest())


def check(stream, size, digest):
    if os.fstat(stream.fileno()).st_size != size:
        raise Problem("Размер сохранённого файла не совпадает.",409)
    if size < 0 or hashlib.file_digest(stream,"sha256").hexdigest() != digest:
        raise Problem("Контрольная сумма файла не совпадает.",409)
    stream.seek(0)


def open_regular(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise Problem("Объект хранилища недоступен.",409) from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Problem("Объект хранилища не является обычным файлом.",409)
    return os.fdopen(fd,"rb")


class Storage:
    def __init__(self, folder):
        self.root=Path(folder).resolve()/"workspace-storage"
        self.objects=self.root/"objects"
        self.staging=self.root/"staging"
        self.file_limit=setting("FILE_MIB",16,1,100)*MIB
        self.count_limit=setting("FILE_COUNT",64,1,500)
        self.sources_limit=setting("SOURCES_MIB",64,1,1024)*MIB
        self.workspace_limit=setting("WORKSPACE_MIB",256,1,5120)*MIB
        self.install_limit=setting("TOTAL_MIB",2048,1,51200)*MIB
        self.min_free=setting("MIN_FREE_MIB",128,16,1048576)*MIB
        self.worker_seconds=setting("WORKER_SECONDS",30,2,120)
        self.upload_seconds=setting("UPLOAD_SECONDS",180,5,600)
        for directory in (self.root,self.objects,self.staging):
            directory.mkdir(mode=0o700,exist_ok=True)
            if directory.is_symlink() or not directory.is_dir() or directory.stat().st_mode & 0o077:
                raise ValueError("Каталоги хранилища должны быть приватными каталогами без ссылок.")

    @contextmanager
    def guard(self):
        fd=os.open(self.root/".lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"r+b") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            yield

    def ensure_space(self, amount, directory=None):
        if shutil.disk_usage(directory or self.root).free < self.min_free+amount:
            raise Problem("Недостаточно свободного места для записи.",507)

    @contextmanager
    def temporary(self, amount, channel=None):
        """One upload and one bounded worker at a time, independent of SQLite."""
        if channel is None:
            self.ensure_space(amount)
            with TemporaryDirectory(dir=self.staging,prefix="item-") as directory:
                yield Path(directory)
            return
        fd=os.open(self.root/("."+channel),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"r+b") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Problem("Канал занят. Повторите операцию позже.",409) from exc
            # Reserve the maximum for the concurrent channel conservatively.
            self.ensure_space(amount+(self.file_limit if channel=="worker" else 32*MIB))
            with TemporaryDirectory(dir=self.staging,prefix="item-") as directory:
                yield Path(directory)

    def path(self, digest):
        if not isinstance(digest,str) or not DIGEST.fullmatch(digest):
            raise Problem("Недопустимый идентификатор объекта.",409)
        return self.objects/digest

    @contextmanager
    def read(self, record, *, verify=True):
        with open_regular(self.path(record["sha256"])) as stream:
            if verify:
                check(stream,record["size"],record["sha256"])
            yield stream

    def publish(self, file, *, verify_duplicate=True):
        """Call inside guard, before committing any SQLite reference."""
        destination=self.path(file.sha256)
        try:
            os.link(file.path,destination,follow_symlinks=False)
        except FileExistsError:
            with open_regular(destination) as existing:
                if verify_duplicate:
                    check(existing,file.size,file.sha256)
                elif os.fstat(existing.fileno()).st_size != file.size:
                    raise Problem("Объект хранилища повреждён.",409)
        else:
            sync_dir(self.objects)

    def prune(self, db, *, staging=False, candidates=None):
        if candidates is None:
            referenced={r[0] for r in db.execute("SELECT DISTINCT sha256 FROM workspace_files")}
            removal=[p for p in self.objects.iterdir()
                     if DIGEST.fullmatch(p.name) and p.name not in referenced]
        else:
            removal=[self.path(digest) for digest in set(candidates)
                     if not db.execute("SELECT 1 FROM workspace_files WHERE sha256=? LIMIT 1",(digest,)).fetchone()]
        for path in removal:
            path.unlink(missing_ok=True)
        sync_dir(self.objects)
        if staging:
            for path in self.staging.iterdir():
                if path.name.startswith("item-"):
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path)
                    else:
                        path.unlink()


def migrate(db, storage):
    """Incrementally read legacy BLOBs. Published orphans are safe to retry."""
    expected=db.execute("SELECT coalesce(sum(size),0) FROM workspace_files").fetchone()[0]
    if expected:
        storage.ensure_space(2*expected+16*MIB)
    db.execute("DROP TRIGGER immutable_workspace_file")
    db.execute("DROP TRIGGER immutable_workspace_source")
    db.execute("ALTER TABLE workspace_files RENAME TO workspace_files_legacy")
    db.execute("""CREATE TABLE workspace_files(id INTEGER PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
        kind TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL, source INTEGER REFERENCES workspace_files(id)
        DEFERRABLE INITIALLY DEFERRED, size INTEGER NOT NULL, sha256 TEXT NOT NULL, created TEXT NOT NULL,
        UNIQUE(workspace,kind,name,version))""")
    columns="id,workspace,kind,name,version,source,size,sha256,created"
    # No BLOBs enter the SQLite cursor. A failed transfer rolls back the entire schema.
    for row in db.execute(f"SELECT {columns} FROM workspace_files_legacy ORDER BY id"):
        with storage.temporary(row["size"]) as folder, db.blobopen(
                "workspace_files_legacy","content",row["id"],readonly=True) as blob:
            if len(blob)!=row["size"]:
                raise Problem("Размер старого BLOB не совпадает.",409)
            saved=stream_file(blob,row["size"],folder/"data")
            if saved.sha256!=row["sha256"]:
                raise Problem("Контрольная сумма старого BLOB не совпадает.",409)
            storage.publish(saved)
        db.execute(f"INSERT INTO workspace_files({columns}) VALUES(?,?,?,?,?,?,?,?,?)",tuple(row))
    # Legacy rows can be self-referential. Clear those references before dropping their table.
    db.execute("UPDATE workspace_files_legacy SET source=NULL WHERE source IS NOT NULL")
    db.execute("DROP TABLE workspace_files_legacy")
    db.execute("CREATE INDEX workspace_objects ON workspace_files(sha256)")
    db.execute("""CREATE TRIGGER immutable_workspace_file BEFORE UPDATE ON workspace_files
        BEGIN SELECT raise(ABORT,'immutable workspace file'); END""")
    db.execute("""CREATE TRIGGER immutable_workspace_source BEFORE DELETE ON workspace_files WHEN old.kind='source'
        BEGIN SELECT raise(ABORT,'immutable workspace source'); END""")
    db.execute("PRAGMA user_version=9")
