"""Слепые серии. Планирование создаёт только локальные записи, каждый слот запускает оператор."""
import json
import random
import statistics
import uuid
from collections import defaultdict

from . import adapters, factory
from .curriculum import LESSONS, exercise, solve
from .engine import digest
from .learning import context_for
from .management import Problem, string
from .modules import catalog


def environment(academy,model):
    m=academy.models[model]
    c=academy.config.get(model,{})
    return dict(model=m["label"],source=c.get("source","simulator"),revision=m["revision"],
                cost_rank=m.get("cost_rank"),capacity_rank=c.get("capacity_rank"),protocol=m["kind"],generation=c.get("generation",{}),context=c.get("context"),
                output=min(academy.output,c.get("output",academy.output)),timeout=min(academy.timeout,c.get("timeout",academy.timeout)),
                prompt=adapters.PROMPT_VERSION,grader="ids/v1",generator="academy/3",evidence=m["evidence"])


def select_skill(db,role,module,key):
    if key is not None and type(key) is not int:
        raise Problem("Ожидается идентификатор версии Skill.")
    skill=db.execute("""SELECT s.* FROM skills s JOIN runs r ON r.id=s.created_run WHERE s.role=? AND s.module=? AND s.verified_run IS NOT NULL
        AND coalesce(json_extract(r.environment,'$.evaluation_kind'),'model')!='fixture' AND ((? IS NULL AND s.active=1) OR s.id=?)""",(role,module,key,key)).fetchone()
    if not skill:
        raise Problem("Нужен проверенный кандидат или активная версия для этого модуля.",409)
    return skill


def parent(db,skill):
    row=db.execute("SELECT id FROM skills WHERE id=? AND verified_run IS NOT NULL",(skill["parent_id"],)).fetchone()
    return row[0] if row else None


def freeze(db,series_id):
    series=db.execute("SELECT * FROM series WHERE id=?",(series_id,)).fetchone()
    if not series or series["design"]!="longitudinal" or series["skill"] is not None:
        raise Problem("Серия не ожидает фиксации опыта.",409)
    baseline=db.execute("""SELECT count(*) n,max(r.rowid) last FROM runs r JOIN slots t ON t.id=r.slot
        JOIN cases c ON c.id=t.case_id WHERE c.series=? AND t.arm='bare' AND r.status IN ('passed','failed')""",(series_id,)).fetchone()
    if baseline["n"]!=series["size"]*len(json.loads(series["profiles"])):
        raise Problem("Завершите все исходные замеры.",409)
    skill=select_skill(db,series["role"],series["module"],None)
    if not db.execute("SELECT 1 FROM practice_evidence e JOIN runs r ON r.id=e.run WHERE e.skill=? AND r.rowid>? AND r.project=? AND r.level=?",
                      (skill["id"],baseline["last"],series["project"],series["level"])).fetchone():
        raise Problem("Нужна утверждённая практика этого проекта и уровня после исходных замеров.",409)
    if not db.execute("""SELECT 1 FROM runs r JOIN practice_evidence e ON e.skill=r.skill_id
        JOIN runs p ON p.id=e.run WHERE r.skill_id=? AND r.project=? AND r.level=? AND r.mode='exam'
        AND r.status='passed' AND p.rowid>? AND p.rowid<r.rowid AND p.project=r.project""",
        (skill["id"],series["project"],series["level"],baseline["last"])).fetchone():
        raise Problem("Требуется независимый экзамен после практики этой серии.",409)
    memory=context_for(db,series["role"],series["project"])
    if series["tool_version"] is not None and not memory:
        raise Problem("Для четырёх режимов нужна проверенная память проекта или роли.",409)
    prev=parent(db,skill)
    db.execute("UPDATE series SET skill=?,previous=?,memory=? WHERE id=?",(skill["id"],prev,json.dumps(memory),series_id))
    if prev:
        for case in db.execute("SELECT id FROM cases WHERE series=?",(series_id,)).fetchall():
            for model in json.loads(series["profiles"]):
                db.execute("INSERT INTO slots VALUES(?,?,?,'previous')",(str(uuid.uuid4()),case[0],model))


def create(db,academy,req):
    role,module=req.get("role"),req.get("module","base")
    names=req.get("models")
    level,size=req.get("level",1),req.get("size",3)
    project=string(req.get("project","AI Academy"),100)
    if not isinstance(role,str) or role not in LESSONS or not isinstance(module,str) or module not in catalog(role):
        raise Problem("Неизвестный учебный модуль.")
    if type(level) is not int or level not in (1,2,3) or type(size) is not int or not 3<=size<=10:
        raise Problem("Выберите уровень 1–3 и от 3 до 10 заданий.")
    if not isinstance(names,list) or not 1<=len(names)<=4 or any(not isinstance(n,str) or n not in academy.models for n in names) or len(set(names))!=len(names):
        raise Problem("Выберите от одной до четырёх различных моделей.")
    if any("executor" not in academy.models[n]["model_roles"] or not academy.models[n]["enabled"] for n in names):
        raise Problem("Испытанию требуются разрешённые профили исполнителей.",409)
    profiles={n:environment(academy,n) for n in names}
    design=req.get("design","transfer")
    if design not in ("transfer","longitudinal"):
        raise Problem("Неизвестный план испытаний.")
    skill=select_skill(db,role,module,req.get("candidate")) if design=="transfer" else None
    previous=parent(db,skill) if skill else None
    memory=context_for(db,role,project) if skill else []
    key=str(uuid.uuid4())
    tool=req.get("tool_version")
    if tool is not None:
        if module!="revision":
            raise Problem("Программный инструмент доступен для модуля приёмки изменений.")
        factory.get(db,tool,approved=True)
    if tool is not None and design=="transfer" and not memory:
        raise Problem("Для четырёх режимов нужна проверенная память проекта или роли.",409)
    db.execute("""INSERT INTO series(id,created,role,module,level,project,size,profiles,memory,skill,previous,design,tool_version)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (key,academy.clock().isoformat(),role,module,level,project,size,json.dumps(profiles),json.dumps(memory),skill["id"] if skill else None,previous,design,tool))
    arms=["bare","memory","skill","full"]+(["previous"] if previous else [])
    for ordinal in range(1,size+1):
        payload=exercise(role,True,level=level,holdout=True,module=module)
        case=db.execute("INSERT INTO cases(series,ordinal,payload,expected) VALUES(?,?,?,?)",(key,ordinal,json.dumps(payload),json.dumps(solve(role,payload)))).lastrowid
        conditions=[(name,arm) for name in names for arm in arms]
        random.SystemRandom().shuffle(conditions)
        db.executemany("INSERT INTO slots VALUES(?,?,?,?)",[(str(uuid.uuid4()),case,n,a) for n,a in conditions])
    return key


def slot(db,key):
    if not isinstance(key,str):
        raise Problem("Некорректный идентификатор испытания.")
    row=db.execute("""SELECT s.*,c.payload,c.expected,c.ordinal,t.id slot_id,t.model,t.arm FROM slots t
        JOIN cases c ON c.id=t.case_id JOIN series s ON s.id=c.series WHERE t.id=?""",(key,)).fetchone()
    if not row:
        raise Problem("Испытание не найдено.",404)
    return row


def inputs(db,academy,row):
    if json.loads(row["profiles"])[row["model"]]!=environment(academy,row["model"]):
        raise Problem("Изменились параметры модели или протокола испытания. Создайте новую серию.",409)
    if db.execute("SELECT 1 FROM runs WHERE slot=? AND status IN ('passed','failed','running')",(row["slot_id"],)).fetchone():
        raise Problem("Это испытание уже выполнено или выполняется.",409)
    arm=row["arm"]
    if arm!="bare" and row["skill"] is None:
        raise Problem("Сначала завершите исходные замеры и зафиксируйте опыт.",409)
    skill=None
    if arm in ("skill","full","previous"):
        key=row["previous"] if arm=="previous" else row["skill"]
        skill=db.execute("SELECT * FROM skills WHERE id=?",(key,)).fetchone()
    memory=json.loads(row["memory"]) if arm in ("memory","full") else []
    return json.loads(row["payload"]),skill,memory


def summary(db,academy,series):
    profiles=json.loads(series["profiles"])
    groups=defaultdict(list)
    slots=[]
    # Последняя попытка слота. Технические сбои видны до ручного повторного запроса.
    for r in db.execute("""SELECT t.id,t.model,t.arm,c.ordinal,r.status,r.metrics,r.units,r.metering,r.issue,r.cost_micro
        FROM cases c JOIN slots t ON t.case_id=c.id LEFT JOIN runs r ON r.rowid=(
        SELECT max(z.rowid) FROM runs z WHERE z.slot=t.id)
        WHERE c.series=? ORDER BY c.ordinal,t.rowid""",(series["id"],)):
        slots.append({k:r[k] for k in ("id","model","arm","ordinal","status")})
        if r["status"] in ("passed","failed"):
            groups[(r["model"],r["arm"])].append(r)
    results=[]
    for (model,arm),rows in groups.items():
        m=[json.loads(r["metrics"]) for r in rows]
        quality=[x["quality"] for x in m]
        results.append(dict(model=model,arm=arm,n=len(m),passed=sum(x["independent"] for x in m),
            quality=round(statistics.mean(quality),2),spread=round(statistics.pstdev(quality),2),
            critical=sum(r["issue"] in ("format","selection") for r in rows),
            requirements=round(statistics.mean(x["requirements"] for x in m),2),
            seconds=round(sum(x["seconds"] for x in m),4),tokens=sum(r["units"] for r in rows),
            reserved=sum(r["metering"]=="reserve" for r in rows),cost_micro=sum(r["cost_micro"] for r in rows),trajectory=quality))
    complete=all(s["status"] in ("passed","failed") for s in slots)
    effects=[]
    def contrast(left,right):
        a,b=groups.get(left,[]),groups.get(right,[])
        if len(a)!=series["size"] or len(b)!=series["size"]: return
        # SQL возвращает задания по порядку. Сопоставляем метрики строго внутри ordinal.
        pairs=[(json.loads(x["metrics"]),json.loads(y["metrics"])) for x,y in zip(a,b,strict=True)]
        delta=[x["quality"]-y["quality"] for x,y in pairs]
        effects.append(dict(left=list(left),right=list(right),n=len(delta),f1_delta=round(statistics.mean(delta),2),
            pass_delta=sum(x["independent"]-y["independent"] for x,y in pairs),
            regressed=sum(x["independent"]<y["independent"] or x["quality"]<y["quality"] for x,y in pairs)))
    for name in profiles:
        for left,right in (("full","bare"),("memory","bare"),("skill","bare"),("full","skill"),("skill","previous")):
            contrast((name,left),(name,right))
        for other,peer in profiles.items():
            ranks=[profiles[name][k] for k in ("cost_rank","capacity_rank")]+[peer[k] for k in ("cost_rank","capacity_rank")]
            if all(x is not None for x in ranks) and ranks[0]<ranks[2] and ranks[1]<ranks[3]:
                contrast((name,"full"),(other,"bare"))
    candidates=[]
    active=db.execute("SELECT id FROM skills WHERE role=? AND module=? AND active=1",(series["role"],series["module"])).fetchone()
    current_memory=context_for(db,series["role"],series["project"])
    current=bool(active and active[0]==series["skill"] and digest(current_memory)==digest(json.loads(series["memory"])))
    for result in results:
        name=result["model"]
        model=academy.models.get(name)
        if (complete and current and result["arm"]=="full" and result["passed"]==series["size"]
            and model and model["enabled"] and "executor" in model["model_roles"] and model["cost_rank"] is not None
            and series["tool_version"] is None and model["evidence"]=="model" and academy.config[name]["pinned"] and profiles[name]==environment(academy,name)):
            candidates.append((model["cost_rank"],result["seconds"],name))
    return dict(id=series["id"],role=series["role"],project=series["project"],module=series["module"],level=series["level"],
                design=series["design"],tool_version=series["tool_version"],size=series["size"],skill=series["skill"],snapshots=profiles,complete=complete,slots=slots,
                results=results,effects=effects,recommended=min(candidates)[2] if candidates else None)


def recent(db,academy):
    return [summary(db,academy,r) for r in db.execute("SELECT * FROM series ORDER BY rowid DESC LIMIT 20")]
