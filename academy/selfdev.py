"""Operator-driven, append-only engineering evidence. No path writes or Git operations."""
import ast
from contextlib import closing
import difflib
import hashlib
import json
import uuid

from . import selfdev_lab, selfdev_policy, source_review
from .learning import context_for, record_event
from .management import Problem, string

TARGET="curriculum.py"
FUNCTION="grade"
ROLES={"architect","developer","quality","security","examiner","keeper"}
SPEC="Перестановка элементов списка ids должна отклоняться. Состав, кратность, типы и формат ответа должны проверяться по прежним правилам."
BUG="if sorted(ids) == sorted(expected):"


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def migrate(db):
    db.execute("""CREATE TABLE selfdev_jobs(id TEXT PRIMARY KEY, project TEXT NOT NULL, title TEXT NOT NULL,
        base_sha TEXT NOT NULL, base TEXT NOT NULL, stage TEXT NOT NULL, candidate TEXT, report TEXT,
        run TEXT REFERENCES runs(id), review TEXT, memory INTEGER REFERENCES memory(id), created TEXT NOT NULL)""")
    db.execute("""CREATE TABLE selfdev_events(id INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES selfdev_jobs(id),
        at TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL)""")
    db.execute("CREATE UNIQUE INDEX single_selfdev_check ON selfdev_jobs(stage) WHERE stage='checking'")
    db.execute("PRAGMA user_version=6")


def event(db,academy,key,actor,action,detail):
    db.execute("INSERT INTO selfdev_events(job,at,actor,event,detail) VALUES(?,?,?,?,?)",
               (key,academy.clock().isoformat(),actor,action,detail))
    record_event(db,academy.clock(),"selfdev",action+" · "+key)


def index(query=""):
    tokens=query.casefold().split()[:12]
    items=[]
    for name in source_review.SOURCES:
        snapshot=source_review.snapshot(name)
        tree=ast.parse(snapshot["content"])
        imports=[node.module or "" if isinstance(node,ast.ImportFrom) else ", ".join(n.name for n in node.names)
                 for node in tree.body if isinstance(node,(ast.Import,ast.ImportFrom))]
        functions=[]
        for node in tree.body:
            if not isinstance(node,ast.FunctionDef):
                continue
            score=sum(t in node.name.casefold() or t in (ast.get_docstring(node) or "").casefold() for t in tokens)
            if score or not tokens:
                functions.append(dict(name=node.name,first=node.lineno,last=node.end_lineno,score=score))
        functions.sort(key=lambda f:(-f["score"],f["first"]))
        items.append(dict(path=name,sha256=snapshot["sha256"],imports=imports,functions=functions[:12]))
    return items


def location(source):
    return next(node for node in ast.parse(source).body
                if isinstance(node,ast.FunctionDef) and node.name==FUNCTION)


def fixture(source):
    code=ast.get_source_segment(source,location(source))
    defective=code.replace("if ids == expected:",BUG,1)
    if code==defective:
        raise Problem("Контрольный дефект не согласуется с текущей версией.",409)
    return defective


def source_copy(snapshot,fragment):
    # The unchanged prefix and suffix come from an allowlisted, hash-checked file.
    target=location(snapshot)
    lines=snapshot.splitlines(keepends=True)
    return "".join(lines[:target.lineno-1])+fragment.strip("\n")+"\n"+"".join(lines[target.end_lineno:])


def create(academy,req):
    project=string(req.get("project","AI Academy"),100)
    with academy.transaction() as db:
        return {"id":register(db,academy,project)}


def register(db,academy,project):
    snapshot=source_review.snapshot(TARGET)
    base=fixture(snapshot["content"])
    key=str(uuid.uuid4())
    db.execute("""INSERT INTO selfdev_jobs(id,project,title,base_sha,base,stage,created)
         VALUES(?,?,?,?,?,'diagnosed',?)""",(key,project,SPEC,snapshot["sha256"],base,academy.clock().isoformat()))
    event(db,academy,key,"architect","indexed","Снимок и зависимости зафиксированы для "+TARGET+".")
    event(db,academy,key,"quality","diagnosed","В копию введён учебный дефект проверки порядка.")
    event(db,academy,key,"architect","specified",SPEC)
    return key

def find(db,key):
    if not isinstance(key,str):
        raise Problem("Укажите идентификатор эксперимента.")
    row=db.execute("SELECT * FROM selfdev_jobs WHERE id=?",(key,)).fetchone()
    if not row:
        raise Problem("Эксперимент не найден.",404)
    return row


def verify_base(row):
    if source_review.snapshot(TARGET)["sha256"]!=row["base_sha"]:
        raise Problem("Исходник изменился. Создайте новый эксперимент.",409)


def generate(db,row,role):
    verify_base(row)
    if row["stage"]!="diagnosed":
        raise Problem("Проект исправления уже подготовлен.",409)
    count=db.execute("SELECT count(*) FROM selfdev_events WHERE job=? AND event='design_started'",(row["id"],)).fetchone()[0]
    if count>=3:
        raise Problem("Исчерпаны три ручные попытки проектирования.",409)
    memory=[{"id":r["id"],"body":r["body"]} for r in context_for(db,role,row["project"])
            if r["category"] in ("method","strategy") and ("поряд" in r["body"].casefold() or "grade" in r["body"].casefold())][:2]
    instructions=("Предложи исправление только функции grade в учебной копии. Верни чистый JSON: "
                  "analysis (причина), design (план), replacement (полная функция grade(expected, answer)). "
                  "Сохраняй контракт (bool, str). Импорт, декораторы, внешние вызовы и другие файлы запрещены.")
    return [{"role":"system","content":instructions},{"role":"user","content":json.dumps(
        {"spec":row["title"],"fragment":row["base"],"memory":memory},ensure_ascii=False)}],memory


def simulator(base):
    return dict(analysis="Сортировка скрывает изменение порядка.",
                design="Сравнивать исходную последовательность до диагностики перестановки.",
                replacement=base.replace(BUG,"if ids == expected:",1))


def proposal(reply):
    if not isinstance(reply,dict) or set(reply)!={"analysis","design","replacement"}:
        raise Problem("Требуется JSON с analysis, design и replacement.")
    string(reply["analysis"],600)
    string(reply["design"],600)
    try:
        selfdev_policy.validate(reply["replacement"])
    except selfdev_policy.InvalidPatch as exc:
        raise Problem(str(exc)) from exc
    return reply


def save_candidate(db,academy,row,candidate,run,role,note):
    if row["stage"]!="diagnosed":
        raise Problem("Состояние эксперимента изменилось.",409)
    if candidate is None:
        event(db,academy,row["id"],role,"candidate_rejected",note)
        return
    db.execute("UPDATE selfdev_jobs SET candidate=?,run=?,stage='prepared' WHERE id=?",
               (json.dumps(candidate,ensure_ascii=False),run,row["id"]))
    event(db,academy,row["id"],role,"candidate_prepared","Подготовлена изолированная замена grade.")


def run_checks(academy,key,*,team=None):
    with academy.transaction() as db:
        row=find(db,key)
        owner=db.execute("SELECT id FROM teams WHERE selfdev_id=?",(key,)).fetchone()
        if owner and (not team or team[0]!=owner[0]):
            raise Problem("Проверка выполняется из графа команды.",409)
        verify_base(row)
        if row["stage"]!="prepared" or academy.cancel.is_set():
            raise Problem("Нужен подготовленный кандидат и разрешённые запуски.",409)
        if db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone() or db.execute(
            "SELECT 1 FROM selfdev_jobs WHERE stage='checking'").fetchone():
            raise Problem("Дождитесь завершения текущей проверки или запуска.",409)
        cancel=academy.cancel
        if team:
            from . import teams
            cancel=teams.lab_start(db,academy,*team,key)
        db.execute("UPDATE selfdev_jobs SET stage='checking' WHERE id=?",(key,))
        event(db,academy,key,"security","checking","Проверка синтаксиса и лимитов, затем запуск песочницы.")
    code=json.loads(row["candidate"])["replacement"]
    try:
        stable=source_review.snapshot(TARGET)["content"]
        if sha(stable)!=row["base_sha"]:
            raise Problem("База изменилась до запуска песочницы.",409)
        before=source_copy(stable,row["base"])
        after=source_copy(stable,code)
        report=selfdev_lab.compare(row["base"],code,cancel)
        report.update(experimental_base_sha=sha(before),experimental_candidate_sha=sha(after))
    except (RuntimeError,ValueError,OSError,Problem) as exc:
        report={"accepted":False,"error":str(exc)}
    report.update(base_sha=row["base_sha"],candidate_sha=sha(code),
                  source_lines_before=len(row["base"].splitlines()),source_lines_after=len(code.splitlines()),
                  ast_nodes_before=len(list(ast.walk(ast.parse(row["base"])))),
                  ast_nodes_after=len(list(ast.walk(ast.parse(code)))))
    with academy.transaction() as db:
        if cancel.is_set():
            report.update(accepted=False,error="Проверка остановлена.")
        db.execute("UPDATE selfdev_jobs SET stage=?,report=? WHERE id=?",
                   ("verified" if report["accepted"] else "failed",json.dumps(report,ensure_ascii=False),key))
        event(db,academy,key,"examiner","checked","Эталон пройден." if report["accepted"] else "Кандидат отклонён проверкой.")
        if team:
            teams.lab_outcome(db,academy,team[0],report)
    return {"id":key,"report":report}


def recover(db,academy):
    for row in db.execute("SELECT id FROM selfdev_jobs WHERE stage='checking'").fetchall():
        db.execute("UPDATE selfdev_jobs SET stage='prepared',report=NULL WHERE id=?",(row[0],))
        event(db,academy,row[0],"security","interrupted","Незавершённая проверка требует ручного перезапуска.")


def decide(academy,key,req):
    verdict=req.get("verdict")
    if verdict not in ("approved","rejected"):
        raise Problem("Выберите утверждение или отклонение.")
    note=string(req.get("note"),600)
    with academy.transaction() as db:
        return decision(db,academy,key,verdict,note)


def decision(db,academy,key,verdict,note,*,team=None):
    owner=db.execute("SELECT id FROM teams WHERE selfdev_id=?",(key,)).fetchone()
    if owner and owner[0]!=team:
        raise Problem("Решение принимается из графа команды.",409)
    row=find(db,key)
    if row["stage"] not in ("diagnosed","verified","failed","prepared"):
        raise Problem("Решение для этого состояния недоступно.",409)
    if db.execute("SELECT 1 FROM runs WHERE status='running' AND mode='selfdev'").fetchone():
        raise Problem("Дождитесь завершения проектирования.",409)
    memory=None
    if verdict=="approved":
        verify_base(row)
        report=json.loads(row["report"] or "{}")
        if row["stage"]!="verified" or not row["candidate"]:
            raise Problem("Требуется независимая проверка.",409)
        code=json.loads(row["candidate"])["replacement"]
        if (not report.get("accepted") or report.get("candidate_sha")!=sha(code)
                or report.get("harness_sha256")!=selfdev_lab.harness_sha()):
            raise Problem("Требуется успешный независимый отчёт для этой версии.",409)
        body=("При проверке grade порядок ID значим. Сравнение отсортированных списков "
              "скрывало перестановку. Проверяйте точную последовательность; подтверждено "
              f"на {report['after']['passed']} контрольных случаях.")
        memory=db.execute("""INSERT INTO memory(family,version,scope,owner,category,body,origin,status,checked_by,created)
            VALUES(?,1,'project',?,'method',?,?,'verified',?,?)""",
            (key,row["project"],body,"selfdev:"+key,"Оператор: "+note[:200],academy.clock().isoformat())).lastrowid
    db.execute("UPDATE selfdev_jobs SET stage=?,review=?,memory=? WHERE id=?",(verdict,note,memory,key))
    event(db,academy,key,"operator",verdict,note)
    if memory:
        event(db,academy,key,"keeper","experience_saved","Проверенный метод записан в память проекта.")
        event(db,academy,key,"engineer","skill_suggestion",
              "Кандидат для отдельного Skill: проверка точного порядка идентификаторов по эталону.")
    return {"id":key,"stage":verdict,"memory":memory}

def state(academy,key=None):
    with closing(academy.connect()) as db:
        if key is None:
            return [dict(r) for r in db.execute("""SELECT id,title,project,stage,created,memory FROM selfdev_jobs
                ORDER BY rowid DESC LIMIT 80""")]
        row=dict(find(db,key))
        row.pop("base")
        row["events"]=[dict(r) for r in db.execute("SELECT at,actor,event,detail FROM selfdev_events WHERE job=? ORDER BY id",(key,))]
        row["report"]=json.loads(row["report"]) if row["report"] else None
        row["candidate"]=json.loads(row["candidate"]) if row["candidate"] else None
        row["diff"]=None
        if row["candidate"]:
            base=find(db,key)["base"]
            stable=source_review.snapshot(TARGET)["content"]
            if sha(stable)==row["base_sha"]:
                before=source_copy(stable,base)
                after=source_copy(stable,row["candidate"]["replacement"])
                row["diff"]="\n".join(difflib.unified_diff(before.splitlines(),after.splitlines(),
                    fromfile="a/academy/curriculum.py",tofile="b/academy/curriculum.py",lineterm=""))
            else:
                row["stale"]=True
        return row
