"""Bounded streaming ZIP inventory and DOCX text extraction for orchestration."""
from contextlib import contextmanager
import hashlib
from pathlib import PurePosixPath
import stat
import struct
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
from zlib import error as InflateError

from . import docx_edits
from .management import Problem
from .storage import CHUNK, MIB
from .workspace_formats import FILE_LIMIT, MAIN, name_of, tree

ZIP_CAP=64*MIB
DOCX_CAP=32*MIB
ENTRY_CAP=256
DIRECTORY_CAP=256*1024
END = struct.Struct("<4s4H2LH")


def directory(stream):
    stream.seek(0,2)
    length=stream.tell()
    stream.seek(max(0,length-65557))
    tail=stream.read(65557)
    at=tail.rfind(b"PK\x05\x06")
    if at<0 or at+END.size>len(tail):
        raise Problem("Отсутствует центральный каталог ZIP.")
    _,disk,disk_cd,count_on_disk,count,cd_size,cd_offset,comment=END.unpack_from(tail,at)
    if (disk or disk_cd or count!=count_on_disk or not 1<=count<=ENTRY_CAP or
            cd_size>DIRECTORY_CAP or at+END.size+comment!=len(tail) or
            cd_offset+cd_size!=length-len(tail)+at):
        raise Problem("Неподдерживаемый каталог ZIP или превышен лимит.",413)
    stream.seek(0)
    return count,cd_offset


@contextmanager
def archive(stream,max_bytes):
    count,data_end=directory(stream)
    try:
        with ZipFile(stream) as zf:
            entries=zf.infolist()
            if len(entries)!=count or sum(i.file_size for i in entries)>max_bytes:
                raise Problem("Превышен размер комплекта.",413)
            names=set()
            members={}
            for item in entries:
                name=name_of(item.orig_filename[:-1] if item.is_dir() else item.orig_filename)
                canonical=name.casefold()
                kind=stat.S_IFMT(item.external_attr>>16)
                if (canonical in names or kind not in (0,stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                        or item.flag_bits & 1 or item.compress_type not in (ZIP_DEFLATED,ZIP_STORED)
                        or item.file_size>200*max(1,item.compress_size) or not 0<=item.header_offset<data_end):
                    raise Problem("Небезопасный элемент ZIP.")
                names.add(canonical)
                if not item.is_dir():
                    members[name]=item
            files={name.casefold() for name in members}
            if any(str(part) in files for name in names for part in PurePosixPath(name).parents):
                raise Problem("Имя файла используется как каталог.")
            yield zf,members
    except (BadZipFile,EOFError,InflateError,NotImplementedError,RuntimeError) as exc:
        raise Problem("Повреждённый или неподдерживаемый ZIP.") from exc


def inventory(stream,size):
    if size>ZIP_CAP:
        raise Problem("ZIP превышает предел потокового анализа.",413)
    result=[]
    with archive(stream,ZIP_CAP) as (zf,members):
        for name,item in sorted(members.items()):
            digest=hashlib.sha256()
            seen=0
            with zf.open(item) as source:
                while chunk:=source.read(CHUNK):
                    seen+=len(chunk)
                    if seen>item.file_size:
                        raise Problem("Размер распакованных данных не совпадает.",409)
                    digest.update(chunk)
            if seen!=item.file_size:
                raise Problem("Размер распакованных данных не совпадает.",409)
            result.append({"name":name,"size":seen,"sha256":digest.hexdigest()})
    return {"entries":result,"count":len(result),"expanded_bytes":sum(row["size"] for row in result)}


def index_docx(stream,size):
    if size>DOCX_CAP:
        raise Problem("DOCX превышает предел потокового поиска.",413)
    with archive(stream,DOCX_CAP) as (zf,parts):
        if MAIN not in parts or "[Content_Types].xml" not in parts:
            raise Problem("Ожидается пакет Word DOCX.")
        def xml(name):
            if parts[name].file_size>FILE_LIMIT:
                raise Problem("Часть XML превышает предел анализа.",413)
            with zf.open(parts[name]) as member:
                return member.read(FILE_LIMIT+1)
        for name in parts:
            low=name.casefold()
            if "/embeddings/" in low or "/activex/" in low or "vbaproject" in low or low.startswith("_xmlsignatures/"):
                raise Problem("Активные или подписанные пакеты не поддерживаются.")
            if low.endswith(".rels") and any(e.get("TargetMode","").casefold()=="external" for e in tree(xml(name))):
                raise Problem("Внешние связи DOCX не поддерживаются.")
        if not any(item.get("PartName")=="/"+MAIN and item.get("ContentType")==
                   "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                   for item in tree(xml("[Content_Types].xml"))):
            raise Problem("В пакете не объявлен основной документ Word.")
        return docx_edits.index_xml(xml(MAIN))
