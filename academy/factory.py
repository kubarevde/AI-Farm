"""Registry and independent acceptance tests. Candidate programs never run in the server."""
import hashlib
import json
import os
from pathlib import Path
import random
import secrets
import subprocess
import sys

from .management import Problem, string
from .tool_worker import validate

CONTRACT="line-delta/v1"
TEMPLATE={"language":CONTRACT,"split":"universal","delta":"multiset"}
SPEC=("Подсчёт добавленных и удалённых строк. Сравнить точное содержимое строк без учёта порядка. "
      "Повторы считать отдельно. Разделители строк определяются splitlines. Вход — пары before/after, выход — added/removed.")


def migrate(db):
    db.execute("""CREATE TABLE tool_versions(id INTEGER PRIMARY KEY,number INTEGER UNIQUE NOT NULL,
        parent INTEGER REFERENCES tool_versions(id),need TEXT NOT NULL,spec TEXT NOT NULL,code TEXT NOT NULL,
        sha256 TEXT NOT NULL,created TEXT NOT NULL,report TEXT,approved TEXT,active INTEGER DEFAULT 0 NOT NULL)""")
    db.execute("CREATE UNIQUE INDEX active_tool ON tool_versions(active) WHERE active=1")
    db.execute("ALTER TABLE series ADD COLUMN tool_version INTEGER REFERENCES tool_versions(id)")
    db.execute("ALTER TABLE cases ADD COLUMN expected TEXT")
    db.execute("""CREATE TRIGGER frozen_case BEFORE UPDATE OF expected,payload ON cases
        WHEN old.expected IS NOT NULL BEGIN SELECT raise(ABORT,'frozen case'); END""")
    db.execute("ALTER TABLE runs ADD COLUMN tool_version INTEGER REFERENCES tool_versions(id)")
    db.execute("ALTER TABLE runs ADD COLUMN cost_micro INTEGER NOT NULL DEFAULT 0")
    db.execute("CREATE TABLE source_proposals(id INTEGER PRIMARY KEY,path TEXT NOT NULL,sha256 TEXT NOT NULL,body TEXT NOT NULL,created TEXT NOT NULL)")
    db.execute("PRAGMA user_version=4")


def compare(case):
    remainder=case["before"].splitlines()
    added=0
    for line in case["after"].splitlines():
        if line in remainder:
            remainder.remove(line)
        else:
            added+=1
    return {"added":added,"removed":len(remainder)}


def encode(code):
    return json.dumps(code,sort_keys=True,separators=(",",":"))


def sandbox(code,cases,cancel=None):
    if cancel is not None and cancel.is_set():
        raise Problem("Выполнение остановлено.",409)
    validate(code)
    if not 1<=len(cases)<=64 or any(not isinstance(c,dict) or set(c)!={"before","after"} or
                                  any(not isinstance(v,str) or len(v)>32768 for v in c.values()) for c in cases):
        raise Problem("Допускается до 64 пар текстов, до 32768 символов в поле.")
    packet=json.dumps(dict(parent=os.getpid(),code=code,cases=cases)).encode()
    try:
        worker=subprocess.run([sys.executable,"-I","-B","-S",str(Path(__file__).with_name("tool_worker.py"))],
            input=packet,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=3,
            env={"LANG":"C.UTF-8"},close_fds=True,cwd="/")
        if worker.returncode!=0:
            raise Problem("Изоляция недоступна или инструмент завершился с ошибкой.",503)
        result=json.loads(worker.stdout)
    except subprocess.TimeoutExpired:
        raise Problem("Превышен лимит времени инструмента.",503) from None
    if cancel is not None and cancel.is_set():
        raise Problem("Выполнение остановлено.",409)
    return result


def observations(row,data,cancel):
    records=data["records"]
    inputs=[{k:r[k] for k in ("before","after")} for r in records]
    measured=sandbox(json.loads(row["code"]),inputs,cancel)
    return [dict(id=r["id"],**counts) for r,counts in zip(records,measured,strict=True)]


def acceptance(code,cancel):
    cases=[{"before":a,"after":b} for a,b in [
        ("",""),("a\na","a"),("x\r\ny\r\n","y\nx"),("а\n","а\nб"),
        (" x\n","x"),("a\u2028b","a\nb"),("\n",""),("a","a\n")]]
    rng=random.Random(secrets.randbits(128))
    for _ in range(24):
        cases.append({k:rng.choice(["\n","\r\n","\r","\u2028"]).join(
            rng.choices([""," A","A","Б","😀"],k=rng.randrange(1,16))) for k in ("before","after")})
    expected=[compare(case) for case in cases]
    actual=sandbox(code,cases,cancel)
    passed=sum(a==b for a,b in zip(expected,actual))
    return dict(passed=passed,total=len(cases),policy="seccomp-amd64/v1",rubric="line-multiset/v1")


def get(db,key,approved=False):
    if type(key) is not int:
        raise Problem("Требуется номер версии инструмента.")
    row=db.execute("SELECT * FROM tool_versions WHERE id=?",(key,)).fetchone()
    if not row or (approved and not row["approved"]):
        raise Problem("Нужна существующая утверждённая версия инструмента.",409)
    if hashlib.sha256(row["code"].encode()).hexdigest()!=row["sha256"]:
        raise Problem("Контрольная сумма программы не совпала.",409)
    return row


def manage(db,academy,action,req):
    at=academy.clock().isoformat()
    if action=="tool_draft":
        need=string(req.get("need"),600)
        origin=req.get("origin")
        if origin:
            sample=db.execute("SELECT role,module,status,mode FROM runs WHERE id=?",(origin,)).fetchone()
            if not sample or (sample["module"],sample["status"],sample["mode"])!=("revision","failed","practice"):
                raise Problem("Источником потребности может быть неудачная практика приёмки.",409)
            need=(f"Практика {origin} · "+need)[:600]
        code=req.get("code",TEMPLATE)
        validate(code)
        parent=req.get("parent")
        if parent is not None:
            get(db,parent)
        raw=encode(code)
        result=db.execute("""INSERT INTO tool_versions(number,parent,need,spec,code,sha256,created)
            VALUES((SELECT coalesce(max(number),0)+1 FROM tool_versions),?,?,?,?,?,?)""",
            (parent,need,SPEC,raw,hashlib.sha256(raw.encode()).hexdigest(),at)).lastrowid
        return result
    row=get(db,req.get("id"))
    if action=="tool_check":
        if academy.cancel.is_set():
            raise Problem("Выполнение остановлено.",409)
        report=acceptance(json.loads(row["code"]),academy.cancel)
        if row["approved"] and report["passed"]!=report["total"]:
            db.execute("UPDATE tool_versions SET approved=NULL,active=0 WHERE id=?",(row["id"],))
        db.execute("UPDATE tool_versions SET report=? WHERE id=?",(json.dumps(report),row["id"]))
        return report
    if action=="tool_approve":
        report=json.loads(row["report"] or "{}")
        if not report or report["passed"]!=report["total"]:
            raise Problem("Сначала пройдите независимую проверку.",409)
        db.execute("UPDATE tool_versions SET active=0 WHERE active=1")
        db.execute("UPDATE tool_versions SET active=1,approved=coalesce(approved,?) WHERE id=?",(at,row["id"]))
        return row["id"]
    raise Problem("Неизвестная операция Skill Factory.",404)

def design_messages(need):
    return [{"role":"system","content":"Подготовь программу для закрытого языка line-delta/v1. "+SPEC+
        " Верни только JSON с language=line-delta/v1, split (universal или lf) и delta (multiset или set)."},
        {"role":"user","content":need}]
