"""Run trusted file contracts in a separate, bounded process over inherited descriptors."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from . import factory
from .management import Problem
from .storage import MIB, stream_file
from .workspace_formats import name_of
from .workspace_tools import text

OUTPUT_LIMIT=9*MIB
MANIFEST_LIMIT=MIB


def run(storage,folder,stage,job,originals,working,report,active):
    if not active():
        raise Problem("Рабочий этап остановлен.",409)
    with ExitStack() as stack:
        def descriptors(records):
            return [record | {"fd":stack.enter_context(storage.read(record,verify=False)).fileno()}
                    for record in records]
        incoming=descriptors(originals)
        if "skill_code" in job:
            case={}
            for name,record in zip(("before","after"),originals):
                with storage.read(record) as source:
                    case[name]=text(source.read(32769))
            job=job | {"skill_result":factory.sandbox(json.loads(job["skill_code"]),[case])[0]}
        packet={"parent":os.getpid(),"stage":stage,"job":job,"originals":incoming,
                "working":descriptors(working),"report":descriptors(report)}
        spool=stack.enter_context((folder/"output").open("x+b"))
        answer=stack.enter_context((folder/"answer").open("x+b"))
        packet["output"]=spool.fileno()
        request=stack.enter_context((folder/"request").open("x+b"))
        request.write(json.dumps(packet,ensure_ascii=True).encode("ascii"))
        request.seek(0)
        fds=[r["fd"] for label in ("originals","working","report") for r in packet[label]]
        deadline=time.monotonic()+storage.worker_seconds
        with subprocess.Popen([sys.executable,"-I","-B","-S",str(Path(__file__).with_name("workspace_worker.py"))],
                              stdin=request,stdout=answer,stderr=subprocess.DEVNULL,
                              pass_fds=(*fds,spool.fileno()),env={"LANG":"C.UTF-8"},cwd="/") as proc:
            try:
                while proc.poll() is None:
                    if time.monotonic()>=deadline:
                        raise Problem("Превышено время рабочего процесса.",503)
                    if not active():
                        raise Problem("Рабочий этап остановлен.",409)
                    time.sleep(.075)
                if proc.returncode:
                    raise Problem("Рабочий процесс завершился с ошибкой или исчерпал ресурс.",503)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        answer.seek(0)
        data=answer.read(MANIFEST_LIMIT+1)
        if len(data)>MANIFEST_LIMIT:
            raise Problem("Отчёт рабочего процесса превышает лимит.",413)
        try:
            manifest=json.loads(data)
        except (ValueError,UnicodeError) as exc:
            raise Problem("Ответ рабочего процесса повреждён.",503) from exc
        if "error" in manifest:
            raise Problem(manifest["error"],manifest["status"])
        records=manifest["files"]
        length=os.fstat(spool.fileno()).st_size
        if (len(records)>128 or length>OUTPUT_LIMIT or
                sum(item["size"] for item in records)!=length):
            raise Problem("Файлы рабочего процесса превышают лимит.",413)
        spool.seek(0)
        output={}
        for index,item in enumerate(records):
            name=name_of(item["name"])
            size=item["size"]
            if name in output or not 0<=size<=length:
                raise Problem("Манифест рабочего процесса повреждён.",503)
            output[name]=stream_file(spool,size,folder/f"part-{index}")
        return manifest["result"],output,manifest["kind"]
