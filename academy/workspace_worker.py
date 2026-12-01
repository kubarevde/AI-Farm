"""Trusted workspace worker. After imports it can use only inherited descriptors."""
from contextlib import ExitStack
import ctypes
import io
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import sys
from zipfile import ZipFile, ZIP_STORED

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from academy import document_bundle, stream_documents
from academy.management import Problem
from academy.storage import CHUNK, MIB
from academy.workspace_formats import FILE_LIMIT, describe_docx, name_of
from academy.workspace_tools import TOOLS, verified_edit


def isolate(parent):
    if sys.platform!="linux" or os.uname().machine!="x86_64":
        raise RuntimeError("Linux amd64 required")
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.prctl(1,signal.SIGKILL,0,0,0) or os.getppid()!=parent:
        raise RuntimeError("Parent process unavailable")
    for kind,limit in ((resource.RLIMIT_AS,192*MIB),(resource.RLIMIT_CPU,15),
                       (resource.RLIMIT_FSIZE,9*MIB),(resource.RLIMIT_CORE,0)):
        resource.setrlimit(kind,(limit,limit))

    class Filter(ctypes.Structure):
        _fields_=[("code",ctypes.c_ushort),("jt",ctypes.c_ubyte),("jf",ctypes.c_ubyte),("k",ctypes.c_uint32)]

    class Program(ctypes.Structure):
        _fields_=[("length",ctypes.c_ushort),("filters",ctypes.POINTER(Filter))]

    kill=0x80000000
    rules=[(0x20,0,0,4),(0x15,1,0,0xC000003E),(6,0,0,kill),(0x20,0,0,0)]
    # Reads/writes/seeks and stat on inherited descriptors, memory, signals and process exit.
    for number in (0,1,3,5,8,9,10,11,12,13,14,15,17,19,20,24,25,28,39,60,98,131,186,202,218,228,231,273,302,318):
        rules.extend([(0x15,0,1,number),(6,0,0,0x7FFF0000)])
    rules.append((6,0,0,0x00050001))
    filters=(Filter*len(rules))(*(Filter(*rule) for rule in rules))
    program=Program(len(filters),filters)
    # This worker performs descriptor stat/size in the parent and hashes via read;
    # all path opens, sockets and subprocess creation remain outside the allowlist.
    if libc.prctl(38,1,0,0,0) or libc.prctl(22,2,ctypes.byref(program),0,0):
        raise RuntimeError("Cannot install workspace isolation")


def incoming(stack,records):
    import hashlib
    out=[]
    for record in records:
        raw=stack.enter_context(io.FileIO(record["fd"],"rb",closefd=False))
        digest=hashlib.sha256()
        size=0
        while chunk:=raw.read(CHUNK):
            digest.update(chunk)
            size+=len(chunk)
            if size>record["size"]:
                break
        if size!=record["size"] or digest.hexdigest()!=record["sha256"]:
            raise Problem("Контрольная сумма файла не совпадает.",409)
        raw.seek(0)
        out.append(raw)
    return out


def read_small(record,handle,limit=FILE_LIMIT):
    if record["size"]>limit:
        raise Problem("Файл хранится, но превышает предел этого инструмента.",413)
    return handle.read(limit+1)


def execute(packet,spool):
    stage,job=packet["stage"],packet["job"]
    if job.get("workflow")=="dynamic":
        with ExitStack() as stack:
            record=packet["originals"][0]
            stream=incoming(stack,packet["originals"])[0]
            source=document_bundle.ref(record)
            if job["op"]=="checksum":
                result={"digest":source["sha256"],"source":source}
            elif job["op"]=="inventory":
                result=stream_documents.inventory(stream,record["size"])|{"source":source}
            elif job["op"]=="search_docx":
                index={"documents":[stream_documents.index_docx(stream,record["size"])|{"source":source}]}
                hits=document_bundle.fragments(index,job["query"],limit=1800)
                result={"evidence":[{"text":h["fragment"]["text"],"source":source,
                    "paragraph":h["fragment"]["paragraph"],"offset":h["fragment"]["offset"]} for h in hits]}
            elif job["op"]=="read":
                result={"evidence":[{"text":text(read_small(record,stream))[:1200],"source":source}]}
            else:
                raise Problem("Неизвестный зарегистрированный инструмент.")
            return result,{},None
    if job.get("workflow")=="bundle":
        with ExitStack() as stack:
            groups=[list(zip(packet[k],incoming(stack,packet[k]))) for k in ("originals","working","report")]
            return document_bundle.execute(stage,job,*groups,spool)
    tool,args,ids=job["tool"]["id"],job["parameters"],job["inputs"]
    originals,working=packet["originals"],packet["working"]
    with ExitStack() as stack:
        source=incoming(stack,originals)
        derived=incoming(stack,working)
        if stage=="analyze":
            result={"files":[{k:r[k] for k in ("name","size","sha256")} for r in originals]}
            if tool=="docx_replace":
                structure=describe_docx(read_small(originals[0],source[0]))
                result["document"]={"paragraphs_shown":len(structure["paragraphs"]),
                                    "tables_shown":len(structure["tables"]),"parts":len(structure["parts"])}
            return result,{},None
        if stage=="apply":
            ref=tool+"/1"
            if "skill_result" in job:
                out=job["skill_result"]
                ref="Skill Factory #"+str(job["skill_version"])
            elif tool=="checksum":
                out={"files":[{"sha256":item["sha256"],"bytes":item["size"]} for item in originals]}
            else:
                out=TOOLS[tool].run([read_small(rec,f) for rec,f in zip(originals,source)],args)
            entries=out if TOOLS[tool].result=="files" else {"tool-report.json":encode(out)}
            if not entries:
                raise Problem("Инструмент не вернул файлов.",409)
            return {"tool":ref,"outputs":sorted(entries)},entries,"working"
        if stage=="verify":
            output={r["name"]:read_small(r,handle,9*MIB) for r,handle in zip(working,derived)}
            inputs=[read_small(r,f) for r,f in zip(originals,source)] if tool in ("docx_replace","text_replace","text_compare") else []
            accepted=verified_edit(tool,inputs,args,output)
            if tool=="text_compare" and json.loads(output["tool-report.json"])!=TOOLS[tool].run(inputs,args):
                raise Problem("Результат Skill не совпал с независимым подсчётом.",409)
            if tool=="checksum" and json.loads(output["tool-report.json"])["files"]!=[
                    {"sha256":r["sha256"],"bytes":r["size"]} for r in originals]:
                raise Problem("Инструмент вернул неверную контрольную сумму.",409)
            accepted.update(tool=tool,originals=ids,artifacts=[{k:f[k] for k in ("name","version","sha256","size")} for f in working])
            return accepted,{"verification.json":encode(accepted)},"report"
        checks=packet["report"]
        report=incoming(stack,checks)
        with ZipFile(spool,"w",ZIP_STORED) as archive:
            for name,handle in [("results/"+r["name"],f) for r,f in zip(working,derived)]+[("verification.json",report[0])]:
                with archive.open(name_of(name),"w") as entry:
                    shutil.copyfileobj(handle,entry,length=CHUNK)
        size=spool.tell()
        spool.seek(0)
        import hashlib
        digest=hashlib.file_digest(spool,"sha256").hexdigest()
        return {"sha256":digest,"size":size,"files":len(working)+1},None,"archive"


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True).encode()


def main():
    packet=json.load(sys.stdin)
    # Load lazy modules and create descriptors before installing the filter.
    import encodings.ascii
    import encodings.cp437
    import encodings.utf_8
    import hashlib
    with io.FileIO(packet["output"],"w+b",closefd=False) as spool:
        isolate(packet["parent"])
        try:
            result,entries,kind=execute(packet,spool)
            if entries is None:
                files=[{"name":"workspace.zip","size":spool.seek(0,2)}]
            else:
                files=[]
                for name,content in entries.items():
                    spool.write(content)
                    files.append({"name":name,"size":len(content)})
            usage=resource.getrusage(resource.RUSAGE_SELF)
            result["resources"]={"peak_rss_kib":usage.ru_maxrss,"cpu_seconds":round(usage.ru_utime+usage.ru_stime,4)}
            answer={"result":result,"files":files,"kind":kind}
        except Problem as exc:
            answer={"error":str(exc),"status":exc.status}
        os.write(1,encode(answer))


if __name__=="__main__":
    main()
