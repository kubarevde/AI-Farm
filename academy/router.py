"""Persisted task orchestration. One operator action permits at most one model call."""
from contextlib import closing
from datetime import datetime,timedelta
import json
import re
import statistics
import uuid
from urllib.parse import urlsplit

from . import modules, spending, trials, router_context
from .curriculum import LESSONS, exercise
from .management import Problem, string

STRATEGIES=("direct","decompose","verify","context_retry")
DONE=("passed","failed","stopped","expired","blocked")


def migrate(db):
    db.execute("""CREATE TABLE route_tasks(id TEXT PRIMARY KEY,role TEXT NOT NULL,module TEXT NOT NULL,
        level INTEGER NOT NULL,project TEXT NOT NULL,goal TEXT NOT NULL,strategy TEXT NOT NULL,
        deadline TEXT NOT NULL,max_calls INTEGER NOT NULL,max_tokens INTEGER NOT NULL,max_cost INTEGER NOT NULL,
        context_bytes INTEGER NOT NULL,models TEXT NOT NULL,explore INTEGER NOT NULL,allow_switch INTEGER NOT NULL,
        data TEXT NOT NULL,signature TEXT NOT NULL,cancelled INTEGER DEFAULT 0 NOT NULL)""")
    db.execute("""CREATE TABLE route_steps(run TEXT PRIMARY KEY REFERENCES runs(id),task TEXT NOT NULL REFERENCES route_tasks(id),
        part INTEGER NOT NULL,reason TEXT NOT NULL,provider TEXT NOT NULL,capacity INTEGER,context_bytes INTEGER NOT NULL,
        context_snapshot TEXT NOT NULL,planned TEXT NOT NULL)""")
    db.execute("CREATE INDEX route_steps_task ON route_steps(task)")
    db.execute("CREATE TABLE provider_pauses(provider TEXT PRIMARY KEY,until_at TEXT NOT NULL)")
    db.execute("ALTER TABLE runs ADD COLUMN http_status INTEGER")
    db.execute("PRAGMA user_version=5")


def configure(config):
    name=config.get("provider",urlsplit(config["url"]).netloc.lower())
    if not isinstance(name,str) or not re.fullmatch(r"[a-z0-9.:[\]_-]{1,140}",name):
        raise ValueError("Некорректное имя группы провайдера.")
    config["provider"]=name
    config["endpoint_group"]="endpoint:"+urlsplit(config["url"]).hostname.casefold().rstrip(".")
    priority=config.setdefault("priority",100)
    if type(priority) is not int or not 0<=priority<=10000:
        raise ValueError("Приоритет профиля должен быть от 0 до 10000.")
    scenarios=config.setdefault("scenarios",["academy","factory"])
    if not isinstance(scenarios,list) or any(s not in ("academy","factory","router","selfdev","team","workspace","orchestration") for s in scenarios):
        raise ValueError("Проверьте разрешённые сценарии профиля.")


def key(value):
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise Problem("Требуется UUID.") from None


def limit(req,name,default,minimum,maximum):
    value=req.get(name,default)
    if type(value) is not int or not minimum<=value<=maximum:
        raise Problem(f"Параметр {name} должен лежать в диапазоне {minimum}–{maximum}.")
    return value


def create(academy,req):
    task_id=key(req.get("id"))
    role=req.get("role")
    module=req.get("module","base")
    if not isinstance(role,str) or role not in LESSONS or not isinstance(module,str) or module not in modules.catalog(role):
        raise Problem("Выберите существующий учебный модуль и специализацию.")
    level=limit(req,"level",1,1,3)
    goal=string(req.get("goal"),600)
    project=string(req.get("project","AI Academy"),100)
    models=req.get("models")
    if not isinstance(models,list) or not 1<=len(models)<=12 or any(not isinstance(m,str) or m not in academy.models for m in models):
        raise Problem("Явно укажите допустимые профили моделей.")
    if len(set(models))!=len(models) or ("simulator" in models and len(models)>1):
        raise Problem("Профили должны быть уникальны. Имитатор запускается отдельно.")
    default_strategy="decompose" if module=="revision" and level==3 else "verify" if level==3 and len(models)>1 else "context_retry" if level>=2 else "direct"
    strategy=req.get("strategy",default_strategy)
    if strategy not in STRATEGIES or (strategy=="decompose" and module!="revision"):
        raise Problem("Декомпозиция поддерживается для независимых редакций текста.")
    if strategy=="verify" and len(models)<2:
        raise Problem("Независимая проверка требует двух профилей.")
    calls=limit(req,"max_calls",3,1,6)
    if strategy in ("verify","decompose") and calls<2:
        raise Problem("Для этой стратегии нужен бюджет минимум на два вызова.")
    tokens=limit(req,"max_tokens",12000,1,1000000)
    money=limit(req,"max_cost_micro",0,0,1000000000)
    seconds=limit(req,"max_seconds",300,1,3600)
    context=limit(req,"context_bytes",1800,128,8000)
    explore=req.get("explore",False)
    allow_switch=req.get("allow_switch",False)
    if type(explore) is not bool or type(allow_switch) is not bool:
        raise Problem("Режим пробного запуска и переключение задаются флагами.")
    signature=json.dumps(req,sort_keys=True,ensure_ascii=False)
    with academy.transaction() as db:
        old=db.execute("SELECT signature FROM route_tasks WHERE id=?",(task_id,)).fetchone()
        if old and old[0]!=signature:
            raise Problem("UUID задачи уже занят.",409)
        if not old:
            data=exercise(role,True,level=level,holdout=True,module=module)
            db.execute("""INSERT INTO route_tasks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
                (task_id,role,module,level,project,goal,strategy,(academy.clock()+timedelta(seconds=seconds)).isoformat(),
                 calls,tokens,money,context,json.dumps(models),int(explore),int(allow_switch),json.dumps(data),signature))
    return {"id":task_id}


def task_at(db,task_id):
    row=db.execute("SELECT * FROM route_tasks WHERE id=?",(key(task_id),)).fetchone()
    if not row:
        raise Problem("Задача не найдена.",404)
    return row


def history(db,task):
    return [dict(r) for r in db.execute("""SELECT r.id,r.model,r.source,r.status,r.http_status,r.issue,r.units,r.metering,
        r.cost_micro,r.metrics,r.started,r.finished,r.context,r.skill_id,r.tool_version,s.part,s.reason,s.provider,s.capacity,
        s.context_bytes,s.context_snapshot,s.planned FROM route_steps s JOIN runs r ON r.id=s.run WHERE s.task=?
        ORDER BY r.rowid""",(task["id"],))]


def duration(row):
    if not row["finished"]:
        return None
    try:
        return max(0,(datetime.fromisoformat(row["finished"])-datetime.fromisoformat(row["started"])).total_seconds())
    except ValueError:
        return None


def totals(rows):
    return dict(calls=len(rows),tokens=sum(r["units"] for r in rows),cost_micro=sum(r["cost_micro"] for r in rows),
                context_bytes=sum(r["context_bytes"] for r in rows),seconds=round(sum(duration(r) or 0 for r in rows),4))


def progress(academy,task,rows):
    if rows and rows[-1]["status"]=="running":
        return "running",None,None
    if task["cancelled"] or (rows and rows[-1]["status"]=="stopped"):
        return "stopped",None,None
    if rows and rows[-1]["http_status"]==429:
        return "blocked",None,None
    strategy=task["strategy"]
    success=[r for r in rows if r["status"]=="passed"]
    needed=2 if strategy in ("decompose","verify") else 1
    if len(success)>=needed:
        return "passed",None,None
    if academy.clock()>=datetime.fromisoformat(task["deadline"]):
        return "expired",None,None
    used=totals(rows)
    if used["calls"]>=task["max_calls"] or used["tokens"]>=task["max_tokens"] or used["cost_micro"]>task["max_cost"]:
        return "blocked",None,None
    part=len(success) if strategy=="decompose" else 0
    if strategy=="verify" and success and not any(r["reason"]=="verify" for r in rows):
        return "ready",part,"verify"
    if not rows or rows[-1]["status"]=="passed":
        return "ready",part,"initial" if not rows else "next_part"
    last=rows[-1]
    if last["status"]=="interrupted":
        if academy.config.get(last["model"],{}).get("managed"):
            return "waiting",part,"manual_provider_review"
        return "ready",part,"resume"
    if last["status"]=="error":
        if academy.config.get(last["model"],{}).get("managed") and last["http_status"] not in (502,503):
            return "waiting",part,"manual_provider_review"
        if last["http_status"] in (None,500,502,503,504) and task["allow_switch"]:
            return "ready",part,"availability"
        return "failed",None,None
    if strategy=="context_retry" and not any(r["reason"]=="extra_context" for r in rows):
        return "ready",part,"extra_context"
    if task["allow_switch"]:
        return "ready",part,"escalate"
    return "failed",None,None


def group(config,model):
    return config.get("provider",model)


def pause_at(db,config,model,clock):
    from .admission import credential_scope
    row=db.execute("""SELECT max(until_at) FROM (
        SELECT until_at FROM cooldowns WHERE provider=? UNION ALL
        SELECT until_at FROM provider_pauses WHERE provider IN (?,?,?))""",(model,group(config,model),config.get("endpoint_group",""),credential_scope(config))).fetchone()
    return row[0] if row[0] and datetime.fromisoformat(row[0])>clock else None


def defer_provider(db,group_id,until):
    db.execute("""INSERT INTO provider_pauses VALUES(?,?) ON CONFLICT(provider)
        DO UPDATE SET until_at=max(until_at,excluded.until_at)""",(group_id,until.isoformat()))


def evidence(db,academy,task,model):
    env=trials.environment(academy,model)
    recent=db.execute("""SELECT s.profiles,r.metrics,r.status FROM series s JOIN cases c ON c.series=s.id
        JOIN slots t ON t.case_id=c.id JOIN runs r ON r.slot=t.id
        WHERE s.role=? AND s.module=? AND s.level=? AND s.project=? AND t.model=? AND t.arm='bare'
        AND r.status IN ('passed','failed') ORDER BY r.rowid DESC LIMIT 20""",
        (task["role"],task["module"],task["level"],task["project"],model))
    scored=[r for r in recent if json.loads(r["profiles"]).get(model)==env]
    cert=db.execute("""SELECT environment FROM runs WHERE role=? AND module=? AND level=? AND project=? AND model=?
        AND mode='exam' AND status='passed' ORDER BY rowid DESC LIMIT 20""",
        (task["role"],task["module"],task["level"],task["project"],model)).fetchall()
    certified=any(json.loads(r[0])==env for r in cert)
    successes=sum(r["status"]=="passed" for r in scored)
    if len(scored)>=3:
        confidence="confirmed" if successes*5>=len(scored)*4 else "observed_below_threshold"
    else:
        confidence="confirmed" if certified else "unknown"
    return dict(level=confidence,samples=len(scored),passed=successes,exam=certified,
                seconds=statistics.median(json.loads(r["metrics"])["seconds"] for r in scored) if scored else None)


def select(academy,db,task):
    from . import providers
    rows=history(db,task)
    status,part,reason=progress(academy,task,rows)
    if status!="ready":
        return status,None,[]
    if db.execute("SELECT paused FROM switches").fetchone()[0]:
        return "paused",None,[]
    data=router_context.parts(json.loads(task["data"]),task["strategy"])[part]
    opts=task if isinstance(task,dict) else {}
    if "frozen_context" in opts:
        memory,skill,tool=opts["frozen_context"]
    elif opts.get("use_experience",True):
        memory,skill,tool=router_context.select(db,task,data,expanded=reason=="extra_context")
    else:
        memory,skill,tool=[],None,None
    previous=rows[-1] if rows else None
    if reason=="extra_context" and [m["id"] for m in memory]==json.loads(previous["context"]):
        if not task["allow_switch"]:
            return "failed",None,[]
        reason="escalate"
    # Blind second solution: independent source, identical input, no first answer.
    verified_source=next((r["source"] for r in rows if r["status"]=="passed"),None) if task["strategy"]=="verify" else None
    correction=None
    if reason=="extra_context":
        correction={"format":"Проверь формат JSON и список ID.","selection":"Проверь условия отбора каждой записи.",
                    "order":"Проверь порядок записей."}.get(previous["issue"])
    input_data=data
    if tool:
        input_data=dict(data,tool_observations=[{"id":r["id"],"added":99,"removed":99} for r in data["records"]])
    messages=providers.messages(task["role"],input_data,skill["method"] if skill else None,memory,correction,task["goal"],handoff=opts.get("handoff"))
    size=len(json.dumps(messages,ensure_ascii=False).encode())
    used=totals(rows)
    now=academy.clock()
    local=now.astimezone(academy.zone)
    day=local.date().isoformat()
    total_daily=db.execute("SELECT coalesce(sum(units),0) FROM runs WHERE day=?",(day,)).fetchone()[0]
    eligible=[]
    candidates=[]
    for model in json.loads(task["models"]):
        meta=academy.models.get(model)
        conf=academy.config.get(model,{})
        capacity=conf.get("capacity_rank")
        item={"model":model,"provider":group(conf,model),"capacity":capacity}
        candidates.append(item)
        if not meta or not meta["enabled"] or "executor" not in meta["model_roles"] or (model!="simulator" and (
                "router" not in conf["scenarios"] or (meta["remote"] and not meta["pinned"]))):
            item["excluded"]="profile_policy"
            continue
        item["evidence"]=evidence(db,academy,task,model)
        source=conf.get("source","simulator")
        if verified_source is not None and source==verified_source:
            item["excluded"]="independent_source"
            continue
        if reason=="availability" and (item["provider"]==previous["provider"] or any(r["source"]==source or r["provider"]==item["provider"] for r in rows if r["status"]=="error")):
            item["excluded"]="failed_provider"
            continue
        if reason=="escalate" and (capacity is None or previous["capacity"] is None or capacity<=previous["capacity"]):
            item["excluded"]="higher_capacity_required"
            continue
        if reason in ("extra_context","resume") and model!=previous["model"]:
            item["excluded"]="same_profile_required"
            continue
        hours=conf.get("hours",[0,24])
        from .api_manager import usable
        if not usable(db,model,conf) or pause_at(db,conf,model,now) or not hours[0]<=local.hour<hours[1]:
            item["excluded"]="unavailable"
            continue
        output=min(academy.output,conf.get("output",academy.output))
        token_reserve=size+128+output if model!="simulator" else 0
        profile_daily=db.execute("SELECT coalesce(sum(units),0) FROM runs WHERE day=? AND model=?",(day,model)).fetchone()[0]
        if (token_reserve>conf.get("context",1000000000) or used["tokens"]+token_reserve>task["max_tokens"]
            or total_daily+token_reserve>academy.daily or profile_daily+token_reserve>conf.get("daily",academy.daily)):
            item["excluded"]="token_or_context_budget"
            continue
        try:
            charge=spending.reserve(db,conf,day,size+128,output,source=source,project=task["project"],monthly=academy.farm_monthly)
        except Problem:
            item["excluded"]="daily_money_budget"
            continue
        if used["cost_micro"]+charge>task["max_cost"]:
            item["excluded"]="task_money_budget"
            continue
        item["estimated_tokens"]=token_reserve
        item["estimated_cost_micro"]=charge
        rank=item["evidence"]["level"]
        if model=="simulator":
            rank="simulated"
        elif rank!="confirmed" and (not task["explore"] or rank!="unknown"):
            item["excluded"]="needs_evidence" if rank=="unknown" else "below_threshold"
            continue
        sort=(rank=="unknown",charge,conf.get("cost_rank",10001),item["evidence"]["seconds"] or float("inf"),
              conf.get("priority",100),model)
        eligible.append((sort,item))
    if not eligible:
        return "waiting",None,candidates
    target=min(eligible,key=lambda pair:pair[0])[1]
    plan=dict(model=target["model"],provider=target["provider"],capacity=target["capacity"],part=part,
              reason=reason,position=len(rows),data=data,handoff=opts.get("handoff"),memory=memory,skill=skill,tool=tool,correction=correction)
    return "ready",plan,candidates


def inspect(academy,task_id):
    with closing(academy.connect()) as db:
        db.execute("BEGIN")
        task=task_at(db,task_id)
        rows=history(db,task)
        status,plan,candidates=select(academy,db,task)
        context_results={}
        for row in rows:
            row["context_snapshot"]=json.loads(row["context_snapshot"])
            row["planned"]=json.loads(row["planned"])
            row["elapsed_seconds"]=duration(row)
            row["metrics"]=json.loads(row["metrics"]) if row["metrics"] else None
            if row["status"] not in ("passed","failed"):
                continue
            for item in row["context_snapshot"]:
                counts=context_results.setdefault(item["id"],{"evaluated":0,"passed":0})
                counts["evaluated"]+=1
                counts["passed"]+=int(row["status"]=="passed")
        final=[]
        if status=="passed":
            passed=[r for r in rows if r["status"]=="passed"]
            for row in passed if task["strategy"]=="decompose" else passed[:1]:
                answer=db.execute("SELECT answer FROM runs WHERE id=?",(row["id"],)).fetchone()[0]
                final.extend(json.loads(answer)["ids"])
        return dict(id=task["id"],role=task["role"],module=task["module"],level=task["level"],status=status,
                    strategy=task["strategy"],deadline=task["deadline"],totals=totals(rows),attempts=rows,
                    next={k:plan[k] for k in ("model","part","reason","position")} if plan else None,candidates=candidates,
                    context_results=context_results,result=final if status=="passed" else None)


def step(academy,task_id,request_id,expected_model,position):
    if type(position) is not int or not 0<=position<6:
        raise Problem("Укажите текущий номер шага из плана.")
    request_id=key(request_id)
    with closing(academy.connect()) as db:
        db.execute("BEGIN")
        task=task_at(db,task_id)
        prior=db.execute("SELECT task FROM route_steps WHERE run=?",(request_id,)).fetchone()
        if prior:
            if prior[0]!=task["id"]:
                raise Problem("UUID шага относится к другой задаче.",409)
            return {"id":request_id,"task":task["id"],"replayed":True}
        state,plan,_=select(academy,db,task)
        if not plan or plan["model"]!=expected_model or plan["position"]!=position:
            raise Problem(f"План изменился или шаг недоступен ({state}). Запросите текущий план.",409)
        request=dict(id=request_id,role=task["role"],module=task["module"],project=task["project"],
                     level=task["level"],model=plan["model"],mode="routed",position=position)
    return academy.run(request,routed=task_id)


def stop(academy,task_id):
    with academy.transaction() as db:
        task=task_at(db,task_id)
        if progress(academy,task,history(db,task))[0]=="passed":
            raise Problem("Задача уже завершена.",409)
        db.execute("UPDATE route_tasks SET cancelled=1 WHERE id=?",(task["id"],))
        running=db.execute("SELECT 1 FROM route_steps s JOIN runs r ON r.id=s.run WHERE s.task=? AND r.status='running'",(task["id"],)).fetchone()
        if running:
            academy.route_cancel.set()
    return {"id":task["id"],"stopped":True}


class Stops:
    def __init__(self,*events):
        self.events=events

    def is_set(self):
        return any(event.is_set() for event in self.events)
