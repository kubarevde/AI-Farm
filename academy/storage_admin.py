"""Consistent snapshots of workspace metadata and immutable objects."""
import argparse
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
from tempfile import TemporaryDirectory

from .management import Problem
from .storage import GIB, MIB, Storage, open_regular, stream_file, sync_dir

DATABASE_LIMIT=2*GIB


def inspect(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        schema=db.execute("PRAGMA user_version").fetchone()[0]
        if schema not in (8,9,10,11,12,13):
            raise Problem("Поддерживаются снимки SQLite схемы 8–13.")
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise Problem("Повреждена база снимка.")
        objects={}
        if schema>=9:
            for digest,size in db.execute("SELECT DISTINCT sha256,size FROM workspace_files"):
                if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
                    raise Problem("Некорректная ссылка в базе снимка.")
                if type(size) is not int or not 0<=size<=100*MIB or objects.get(digest,size)!=size:
                    raise Problem("Некорректный размер объекта снимка.")
                objects[digest]=size
    return schema,objects


def metadata(name,size):
    info=tarfile.TarInfo(name)
    info.size=size
    info.mode=0o400
    return info


def backup(folder, destination):
    folder,destination=Path(folder),Path(destination)
    if os.path.lexists(destination):
        raise Problem("Файл снимка уже существует.")
    storage=Storage(folder)
    database=folder/"academy.sqlite3"
    with storage.guard(), TemporaryDirectory(dir=destination.parent,prefix=".snapshot-") as scratch:
        path=Path(scratch)
        snap=path/"academy.sqlite3"
        storage.ensure_space(2*database.stat().st_size+16*MIB,destination.parent)
        with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True)) as source, closing(sqlite3.connect(snap)) as target:
            source.backup(target)
        schema,objects=inspect(snap)
        storage.ensure_space(snap.stat().st_size+sum(objects.values())+16*MIB,destination.parent)
        with (path/"snapshot.tar").open("xb") as output:
            with tarfile.open(fileobj=output,mode="w|") as archive:
                with snap.open("rb") as stream:
                    size=os.fstat(stream.fileno()).st_size
                    header=json.dumps({"format":1,"schema":schema,"size":size,
                                       "sha256":hashlib.file_digest(stream,"sha256").hexdigest()}).encode()
                    archive.addfile(metadata("manifest.json",len(header)),io.BytesIO(header))
                    stream.seek(0)
                    archive.addfile(metadata("academy.sqlite3",size),stream)
                for digest,size in sorted(objects.items()):
                    with storage.read({"size":size,"sha256":digest}) as stream:
                        archive.addfile(metadata("objects/"+digest,size),stream)
            output.flush()
            os.fchmod(output.fileno(),0o600)
            os.fsync(output.fileno())
        os.link(path/"snapshot.tar",destination,follow_symlinks=False)
        sync_dir(destination.parent)
    return schema,len(objects)


def restore(archive_path,destination):
    destination=Path(destination)
    if os.path.lexists(destination):
        raise Problem("Для восстановления требуется ещё не существующий каталог.")
    with TemporaryDirectory(dir=destination.parent,prefix=".restore-") as scratch:
        folder=Path(scratch)/"data"
        folder.mkdir(mode=0o700)
        storage=Storage(folder)
        with open_regular(archive_path) as source, tarfile.open(fileobj=source,mode="r|") as archive:
            def entry(name,size=None):
                item=archive.next()
                if not item or not item.isreg() or item.type!=tarfile.REGTYPE or item.name!=name or (size is not None and item.size!=size):
                    raise Problem("Неверная или отсутствующая запись снимка.")
                return item

            first=entry("manifest.json")
            if not 0<first.size<=512:
                raise Problem("Некорректный размер манифеста.")
            header=json.load(archive.extractfile(first))
            if (not isinstance(header,dict) or header.get("format")!=1 or type(header.get("size")) is not int
                    or not 0<header["size"]<=DATABASE_LIMIT):
                raise Problem("Неизвестный формат снимка.")
            storage.ensure_space(header["size"],folder)
            saved=stream_file(archive.extractfile(entry("academy.sqlite3",header["size"])),header["size"],folder/"db")
            if saved.sha256!=header.get("sha256"):
                raise Problem("Контрольная сумма базы снимка не совпадает.")
            saved.path.chmod(0o600)
            database=folder/"academy.sqlite3"
            saved.path.rename(database)
            schema,objects=inspect(database)
            if schema!=header.get("schema"):
                raise Problem("Версия базы не совпадает с манифестом.")
            storage.ensure_space(sum(objects.values()),folder)
            for digest,size in sorted(objects.items()):
                with storage.temporary(size) as path:
                    item=stream_file(archive.extractfile(entry("objects/"+digest,size)),size,path/"data")
                    if item.sha256!=digest:
                        raise Problem("Контрольная сумма объекта снимка не совпадает.")
                    storage.publish(item)
            if archive.next() is not None:
                raise Problem("Снимок содержит лишние записи.")
        sync_dir(folder)
        if os.path.lexists(destination):
            raise Problem("Целевой каталог уже существует.")
        folder.rename(destination)
        sync_dir(destination.parent)
    return schema,len(objects)


def main():
    parser=argparse.ArgumentParser(description="Согласованный снимок AI Farm или восстановление в новый каталог.")
    parser.add_argument("command",choices=("backup","restore"))
    parser.add_argument("--data",required=True)
    parser.add_argument("--archive",required=True)
    args=parser.parse_args()
    os.umask(0o077)
    try:
        schema,count=backup(args.data,args.archive) if args.command=="backup" else restore(args.archive,args.data)
    except (OSError,ValueError,sqlite3.Error,tarfile.TarError,Problem) as exc:
        parser.exit(1,f"{exc}\n")
    print(f"SQLite schema {schema}; verified objects {count}")


if __name__=="__main__":
    main()
