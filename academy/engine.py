"""Учебные решения и переносимые навыки. Этот модуль никогда не вызывает модели."""
import hashlib
import json
import uuid
from .curriculum import assignment, exercise, solve
from .modules import catalog
from .management import Problem


def digest(value):
    raw=json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()


def issue(expected,answer):
    ids=answer.get("ids") if isinstance(answer,dict) else None
    if not isinstance(ids,list) or any(not isinstance(x,str) for x in ids):
        return "format"
    if sorted(ids)!=sorted(expected):
        return "selection"
    if ids!=expected:
        return "order"
    return None


def propose(db,run,role,module,level,source,label,method,reason):
    if reason=="Успешная практика":
        existing=db.execute("""SELECT s.id FROM skills s JOIN runs r ON r.id=s.created_run WHERE s.role=? AND s.module=?
            AND s.method=? AND r.level=? ORDER BY s.active DESC,s.id DESC LIMIT 1""",(role,module,method,level)).fetchone()
        if existing:
            db.execute("INSERT OR IGNORE INTO practice_evidence VALUES(?,?)",(existing[0],run))
            return existing[0]
    parent=db.execute("SELECT id FROM skills WHERE role=? AND module=? AND active=1",(role,module)).fetchone()
    # Историческое поле version остаётся совместимым с UNIQUE 0.1. UUID обозначает версию переносимого материала.
    version=db.execute("SELECT coalesce(max(version),0)+1 FROM skills WHERE role=?",(role,)).fetchone()[0]
    test=exercise(role,True,level=level,module=module)
    spec={"format":"text/v1","objective":assignment(role,test),"reason":reason,
          "test":{"module":module,"level":level,"generator":"academy/3","rubric":"ids/v1","policy":"fresh-holdout"},
          "dependencies":[],"permissions":["exercise.read","answer.submit"]}
    sid=db.execute("""INSERT INTO skills(role,module,source,label,version,method,created_run,uid,parent_id,spec)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",(role,module,source,label,version,method,run,str(uuid.uuid4()),parent[0] if parent else None,json.dumps(spec,ensure_ascii=False))).lastrowid
    if reason=="Успешная практика":
        db.execute("INSERT INTO practice_evidence VALUES(?,?)",(sid,run))
    return sid


REMEDY={"format":"Проверить JSON и тип ids перед сдачей.",
        "order":"После отбора восстановить требуемый порядок и проверить ограничение выдачи.",
        "selection":"Сверить каждую строку со всеми критериями, включая исключения.",
        "method":"Добавить воспроизводимую инструкцию без конкретных ID."}


def repeated_error(db,row):
    failures=db.execute("""SELECT id,issue FROM runs WHERE role=? AND module=? AND source=? AND level=?
        AND mode='practice' AND status IN ('passed','failed') ORDER BY rowid DESC LIMIT 2""",
        (row["role"],row["module"],row["source"],row["level"])).fetchall()
    if len(failures)!=2 or not failures[0]["issue"] or failures[0]["issue"]!=failures[1]["issue"]:
        return
    method=REMEDY[failures[0]["issue"]]
    if db.execute("SELECT 1 FROM skills WHERE role=? AND module=? AND method=?",(row["role"],row["module"],method)).fetchone():
        return
    propose(db,row["id"],row["role"],row["module"],row["level"],row["source"],row["label"],method,"Повтор ошибки "+failures[0]["issue"])


def remedial(role,module,level,issue,first):
    data=first
    for _ in range(8):
        expected=solve(role,data)
        if issue=="order" and len(expected)<2 or issue=="selection" and not expected:
            data=exercise(role,False,level=level,module=module)
        else:
            break
    return data


def profile(db,role,project,model,environment=None):
    history=[dict(r) for r in db.execute("""SELECT id,module,level,mode,status,model,source,environment,issue,skill_id,started
        FROM runs WHERE role=? AND project=? AND mode IN ('exam','diagnostic','practice')
        AND status IN ('passed','failed') ORDER BY rowid DESC""",(role,project))]
    scoped=[r for r in history if r["model"]==model and (environment is None or json.loads(r["environment"])==environment)]
    exams=[r for r in scoped if r["mode"] in ("exam","diagnostic")]
    tests={}
    for r in exams:
        tests.setdefault((r["module"],r["level"]),[]).append(r)
    skills=[dict(r) for r in db.execute("SELECT id,uid,module,version FROM skills WHERE role=? AND active=1",(role,))]
    cells=[]
    for (module,level),items in tests.items():
        cells.append(dict(module=module,level=level,passed=sum(r["status"]=="passed" for r in items),attempts=len(items),
                          degraded=items[0]["status"]=="failed" and any(r["status"]=="passed" for r in items[1:]),
                          last=items[0]["id"],issue=items[0]["issue"]))
    plan=None
    for level in (1,2,3):
        for module in catalog(role):
            items=tests.get((module,level),[])
            last_practice=next((r for r in scoped if r["module"]==module and r["level"]==level and r["mode"]=="practice"),None)
            if len(items)>=2 and all(r["status"]=="passed" and r["mode"]=="exam" for r in items[:2]):
                continue
            if not items:
                mode,reason="diagnostic","Нет первичной диагностики этого модуля и уровня."
            elif last_practice and last_practice["status"]=="passed" and scoped.index(last_practice)<scoped.index(items[0]):
                mode,reason="exam","После успешной практики нужен независимый экзамен."
            else:
                mode="practice"
                reason=REMEDY.get(items[0]["issue"],"Закрепить решение на новом учебном примере.")
            plan=dict(mode=mode,module=module,level=level,reason=reason,evidence=items[0]["id"] if items else None)
            break
        if plan: break
    if not plan:
        plan=dict(mode="diagnostic",module=exams[-1]["module"],level=3,reason="Повторная проверка сохранения компетенции.",evidence=None)
    portable={}
    for r in history:
        if r["mode"]!="exam" or r["status"]!="passed": continue
        cell=portable.setdefault((r["module"],r["level"]),dict(module=r["module"],level=r["level"],evidence=[]))
        env=json.loads(r["environment"])
        marker={"source":r["source"],"model":r["model"],"revision":env.get("revision"),"kind":env.get("evidence","legacy"),"run":r["id"]}
        if not any(e["source"]==marker["source"] and e["revision"]==marker["revision"] for e in cell["evidence"]):
            cell["evidence"].append(marker)
    return dict(role=role,project=project,model=model,map=cells,portable=list(portable.values()),plan=plan,skills=skills,
                models=sorted({r["model"] for r in history}),history=history[:40])


USES=("fine-tuning","lora","qlora","distillation")


def record_example(db,row):
    if row["mode"]!="practice" or row["status"]!="passed":
        return
    provenance=dict(generator="academy/3",run=row["id"],source=row["source"],environment=json.loads(row["environment"]),
                    prompt_hash=row["prompt_hash"],skill=row["skill_id"],memory=json.loads(row["context"]),
                    verification="ids/v1",project=row["project"])
    db.execute("INSERT INTO examples(run,provenance) VALUES(?,?)",(row["id"],json.dumps(provenance)))


def license_example(db,req,at):
    uses=req.get("uses")
    basis=req.get("basis","")
    if not isinstance(uses,list) or any(u not in USES for u in uses) or not isinstance(basis,str) or len(basis)>400 or (uses and not basis.strip()):
        raise Problem("Укажите назначение и основание прав на вход, ответ и использованные материалы.")
    run=req.get("run")
    if not isinstance(run,str) or not db.execute("SELECT 1 FROM examples WHERE run=?",(run,)).fetchone():
        raise Problem("Нужна независимо проверенная успешная практика.",409)
    db.execute("UPDATE examples SET rights=?,basis=?,approved=? WHERE run=?",(json.dumps(sorted(set(uses))),basis.strip(),at,run))


def export_examples(db,use):
    if use not in USES:
        raise Problem("Неизвестная цель экспорта.")
    for r in db.execute("""SELECT e.*,r.role,r.payload,r.answer FROM examples e JOIN runs r ON r.id=e.run
        WHERE r.mode='practice' AND r.status='passed' AND e.approved IS NOT NULL ORDER BY r.rowid"""):
        rights=json.loads(r["rights"])
        if use not in rights: continue
        payload=json.loads(r["payload"])
        yield {"messages":[{"role":"user","content":json.dumps({"assignment":assignment(r["role"],payload),"input":payload},ensure_ascii=False)},
                           {"role":"assistant","content":json.dumps({"ids":json.loads(r["answer"])["ids"]},ensure_ascii=False)}],
               "provenance":json.loads(r["provenance"]),"permission":{"uses":rights,"basis":r["basis"],"at":r["approved"]}}
