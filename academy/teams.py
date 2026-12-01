"""Durable manual DAG over Academy.run. One reservation per external attempt."""
from contextlib import closing
from datetime import datetime,timedelta
import hashlib
import json
import uuid

from . import engine, factory, modules, router, router_context, selfdev, selfdev_lab
from .curriculum import LESSONS, exercise, grade, solve
from .learning import metrics, record_event
from .management import Problem, string
from .team_plan import compile_plan

TERMINAL=("done","failed","cancelled")
TECHNICAL=(500,502,503,504)


def migrate(db):
    db.execute("""CREATE TABLE team_suites(id TEXT PRIMARY KEY, created TEXT NOT NULL)""")
    db.execute("""CREATE TABLE teams(id TEXT PRIMARY KEY,spec TEXT NOT NULL,payload TEXT NOT NULL,expected TEXT NOT NULL,
        created TEXT NOT NULL,deadline TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 0,stopped INTEGER NOT NULL DEFAULT 0,
        stop_group TEXT,suite TEXT REFERENCES team_suites(id),arm TEXT,selfdev_id TEXT REFERENCES selfdev_jobs(id),
        memory_id INTEGER REFERENCES memory(id))""")
    db.execute("""CREATE TABLE team_nodes(team TEXT NOT NULL REFERENCES teams(id), id TEXT NOT NULL, plan TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',result TEXT,PRIMARY KEY(team,id))""")
    db.execute("""CREATE TABLE team_attempts(run TEXT PRIMARY KEY REFERENCES runs(id),team TEXT NOT NULL, node TEXT NOT NULL,
        provider TEXT NOT NULL,input_bytes INTEGER NOT NULL,FOREIGN KEY(team,node) REFERENCES team_nodes(team,id))""")
    db.execute("CREATE INDEX team_attempts_team ON team_attempts(team,node)")
    db.execute("""CREATE TABLE team_events(id INTEGER PRIMARY KEY,team TEXT NOT NULL REFERENCES teams(id),at TEXT NOT NULL,
        action TEXT NOT NULL,detail TEXT NOT NULL)""")
    db.execute("PRAGMA user_version=7")


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True)


def event(db,academy,key,action,detail):
    db.execute("INSERT INTO team_events(team,at,action,detail) VALUES(?,?,?,?)",
               (key,academy.clock().isoformat(),action,detail))
    record_event(db,academy.clock(),"team_"+action,key)


def settings(academy,req):
    role=req.get("role","planner")
    module=req.get("module","base")
    if not isinstance(role,str) or role not in LESSONS or not isinstance(module,str) or module not in modules.catalog(role):
        raise Problem("Выберите доступную специализацию и модуль.")
    level=router.limit(req,"level",1,1,3)
    strategy=req.get("strategy","auto")
    if strategy=="auto":
        strategy="parallel" if module=="revision" and level==3 else "direct"
    if strategy not in ("direct","council","sequence","parallel","selfdev"):
        raise Problem("Неизвестная стратегия.")
    models=req.get("models",["simulator"])
    if not isinstance(models,list) or not 1<=len(models)<=6 or any(not isinstance(x,str) or x not in academy.models for x in models):
        raise Problem("Выберите от одного до шести известных профилей.")
    if len(set(models))!=len(models) or ("simulator" in models and len(models)>1):
        raise Problem("Имитатор запускается отдельно. Профили должны быть уникальны.")
    if strategy=="council" and len({academy.config.get(m,{}).get("source","simulator") for m in models})<2:
        raise Problem("Совету нужны два разных источника модели.")
    explore=req.get("explore",False)
    context=req.get("experience",True)
    if type(explore) is not bool or type(context) is not bool:
        raise Problem("Проверьте настройки контекста и исследования.")
    calls=router.limit(req,"max_calls",4,1,8)
    if strategy in ("sequence","parallel","council") and calls<2:
        raise Problem("Стратегии нужны минимум два разрешённых вызова.")
    return dict(role=role,module=module,level=level,strategy=strategy,models=models,explore=explore,
        project=string(req.get("project","AI Academy"),100),goal=string(req.get("goal","Проверить требования задачи"),500),
        max_calls=calls,max_tokens=router.limit(req,"max_tokens",24000,1,1000000),
        max_cost=router.limit(req,"max_cost_micro",0,0,1000000000),
        max_seconds=router.limit(req,"max_seconds",1200,10,3600),
        context_bytes=router.limit(req,"context_bytes",1800,128,4000),experience=context)


def insert(db,academy,key,spec,payload,suite=None,arm=None):
    now=academy.clock()
    expected=[] if spec["strategy"]=="selfdev" else solve(spec["role"],payload)
    graph=compile_plan(spec["strategy"],spec["role"],spec["module"])
    db.execute("INSERT INTO teams(id,spec,payload,expected,created,deadline,suite,arm) VALUES(?,?,?,?,?,?,?,?)",
        (key,encode(spec),encode(payload),encode(expected),now.isoformat(),(now+timedelta(seconds=spec["max_seconds"])).isoformat(),suite,arm))
    for plan in graph:
        if plan["kind"]=="solve" and spec["experience"]:
            fragment=payload if plan["part"] is None else router_context.parts(payload,"decompose")[plan["part"]]
            memory,skill,tool=router_context.select(db,spec,fragment)
            plan["snapshot"]=dict(memory=memory,skill=skill["id"] if skill else None,tool=tool["id"] if tool else None)
        db.execute("INSERT INTO team_nodes(team,id,plan) VALUES(?,?,?)",(key,plan["id"],encode(plan)))
    event(db,academy,key,"created","Зафиксирован план, закрытый вход и бюджет.")


def create(academy,req):
    key=router.key(req.get("id"))
    spec=settings(academy,req)
    with academy.transaction() as db:
        old=db.execute("SELECT spec FROM teams WHERE id=?",(key,)).fetchone()
        if old:
            if old[0]!=encode(spec):
                raise Problem("UUID команды занят.",409)
        else:
            payload=exercise(spec["role"],True,level=spec["level"],holdout=True,module=spec["module"])
            insert(db,academy,key,spec,payload)
    return {"id":key}


def find(db,key):
    row=db.execute("SELECT * FROM teams WHERE id=?",(router.key(key),)).fetchone()
    if not row:
        raise Problem("Команда не найдена.",404)
    return dict(row)|{"spec":json.loads(row["spec"])}


def nodes(db,key):
    return {r["id"]:json.loads(r["plan"])|{"status":r["status"],"result":json.loads(r["result"]) if r["result"] else None}
            for r in db.execute("SELECT * FROM team_nodes WHERE team=? ORDER BY coalesce(json_extract(plan,'$.ordinal'),rowid)",(key,))}


def attempts(db,key):
    return [dict(r) for r in db.execute("""SELECT a.node,a.provider,a.input_bytes,r.id,r.model,r.source,r.status,r.http_status,
        r.units,r.cost_micro,r.metering,r.started,r.finished,r.context,r.skill_id,r.tool_version,r.metrics
        FROM team_attempts a JOIN runs r ON r.id=a.run WHERE a.team=? ORDER BY r.rowid""",(key,))]


def totals(rows):
    return dict(calls=len(rows),tokens=sum(r["units"] for r in rows),cost_micro=sum(r["cost_micro"] for r in rows),
        bytes=sum(r["input_bytes"] for r in rows),seconds=round(sum(router.duration(r) or 0 for r in rows),4))


def stopped(row,node):
    return bool(row["stopped"] or row["stop_group"] in node.get("lineage",[node["group"]]))


def ready(academy,row,node,graph):
    if node["status"]!="pending" or stopped(row,node):
        return False
    if academy.clock()>=datetime.fromisoformat(row["deadline"]):
        return False
    conditions=node.get("condition")
    return all(graph[n]["status"] in ("done","skipped") for n in node["needs"]) and (
        conditions is None or graph[conditions["node"]]["result"].get("passed")==conditions["passed"])


def choose(academy,db,row,node,spend,rows):
    from . import providers
    if node["kind"]=="workspace_plan":
        from . import workspaces
        return workspaces.choose_model(academy,db,row,node,spend)
    spec=row["spec"]
    remaining=spec["max_calls"]-spend["calls"]
    if remaining<=0 or spend["tokens"]>=spec["max_tokens"] or spend["cost_micro"]>spec["max_cost"]:
        return None
    model_pool=spec["models"]
    used_sources={r["source"] for r in rows if r["node"]!=node["id"] and r["status"] in ("running","passed","failed")}
    bad_groups={r["provider"] for r in rows if r["node"]==node["id"] and r["status"]=="error"}
    eligible=[]
    for model in model_pool:
        conf=academy.config.get(model,{})
        if model not in academy.models or not academy.models[model]["enabled"]:
            continue
        if model!="simulator" and "team" not in conf["scenarios"]:
            continue
        if spec["strategy"]=="council" and conf.get("source","simulator") in used_sources:
            continue
        if router.group(conf,model) in bad_groups or router.pause_at(db,conf,model,academy.clock()):
            continue
        eligible.append(model)
    if not eligible:
        return None
    data=json.loads(row["payload"])
    if node["part"] is not None:
        data=router_context.parts(data,"decompose")[node["part"]]
    if node["kind"]=="design":
        job=selfdev.find(db,row["selfdev_id"])
        messages,_=selfdev.generate(db,job,node["role"])
        size=len(encode(messages).encode())+128
        candidates=[]
        for name in eligible:
            conf=academy.config.get(name,{})
            m=academy.models[name]
            now=academy.clock().astimezone(academy.zone)
            hours=conf.get("hours",[0,24])
            out=min(academy.output,conf.get("output",academy.output))
            if (not hours[0]<=now.hour<hours[1] or "teacher" not in m["model_roles"]
                or (name!="simulator" and "selfdev" not in conf["scenarios"])):
                continue
            if name!="simulator" and (size+out>min(conf.get("context",10**9),spec["max_tokens"]-spend["tokens"])):
                continue
            candidates.append((conf.get("cost_rank",10001),conf.get("priority",100),name))
        return {"model":min(candidates)[2]} if candidates else None
    snap=node.get("snapshot",{})
    skill=db.execute("SELECT * FROM skills WHERE id=? AND verified_run IS NOT NULL",(snap.get("skill"),)).fetchone()
    tool= None
    if snap.get("tool"):
        try:
            tool=factory.get(db,snap["tool"],approved=True)
        except Problem:
            return None
    context=(snap.get("memory",[]),skill,tool)
    handoff=None
    if spec["experience"] and spec["strategy"]=="sequence" and node["needs"]:
        previous=nodes(db,row["id"])[node["needs"][0]]["result"]
        if previous["rubric"]=="passed":
            handoff={"completed_part":1,"accepted_count":len(previous["ids"]),"independent_check":"passed"}
    task=dict(spec,id=row["id"],deadline=row["deadline"],strategy="direct",models=encode(eligible),data=encode(data),
        cancelled=0,max_calls=remaining,max_tokens=spec["max_tokens"]-spend["tokens"],max_cost=spec["max_cost"]-spend["cost_micro"],
        allow_switch=False,frozen_context=context,handoff=handoff)
    _,plan,_=router.select(academy,db,task)
    return plan


def acknowledge(db,academy,row,node,result,status="done"):
    db.execute("UPDATE team_nodes SET status=?,result=? WHERE team=? AND id=?",
               (status,encode(result),row["id"],node["id"]))
    db.execute("UPDATE teams SET revision=revision+1 WHERE id=?",(row["id"],))
    event(db,academy,row["id"],status,node["id"])


def cancel_descendants(db,academy,row):
    graph=nodes(db,row["id"])
    for n in graph.values():
        if n["status"]=="pending" and (stopped(row,n) or any(graph[p]["status"] in ("failed","cancelled") for p in n["needs"])):
            acknowledge(db,academy,row,n,{"reason":"Остановлена группа или отменена зависимость."},"cancelled")
            n["status"]="cancelled"


def model_outcome(db,academy,team_id,node_id,key):
    row=find(db,team_id)
    node=nodes(db,team_id)[node_id]
    r=db.execute("SELECT status,http_status,answer,metrics,model FROM runs WHERE id=?",(key,)).fetchone()
    if node["kind"] in ("dynamic_propose","dynamic_infer"):
        from . import orchestration
        orchestration.outcome(db,academy,row,node,key)
        return
    if node["kind"]=="workspace_plan":
        from . import workspaces
        workspaces.model_outcome(db,academy,row,node,r)
        return
    status=r["status"]
    if status=="error" and r["http_status"] in TECHNICAL and not (r["http_status"]==504 and academy.config.get(r["model"],{}).get("managed")) and not stopped(row,node):
        acknowledge(db,academy,row,node,{"reason":"Технический отказ, возможна ручная смена провайдера.","run":key},"pending")
    elif status in ("passed","failed") and node["kind"]=="solve":
        answer=json.loads(r["answer"] or "null")
        ids=answer.get("ids") if isinstance(answer,dict) else None
        if not isinstance(ids,list) or len(ids)>200 or any(not isinstance(ident,str) or len(ident)>80 for ident in ids):
            ids=None
        acknowledge(db,academy,row,node,{"ids":ids,"rubric":status,"run":key})
    elif status=="passed" and node["kind"]=="design":
        acknowledge(db,academy,row,node,{"run":key,"experiment":row["selfdev_id"]})
    else:
        acknowledge(db,academy,row,node,{"run":key,"status":status},"cancelled" if status=="stopped" else "failed")
    if r["http_status"]==429:
        db.execute("UPDATE teams SET stopped=1 WHERE id=?",(row["id"],))
        row["stopped"]=1
    cancel_descendants(db,academy,row)


def reserve_check(academy,row,spend,units,cost):
    spec=row["spec"]
    if (spend["calls"]>=spec["max_calls"] or spend["tokens"]+units>spec["max_tokens"]
            or spend["cost_micro"]+cost>spec["max_cost"]):
        raise Problem("Превышен общий бюджет команды.",409)
    remaining=(datetime.fromisoformat(row["deadline"])-academy.clock()).total_seconds()
    if remaining<=0:
        raise Problem("Истёк общий срок команды.",409)
    return remaining


def plan_model(academy,db,team_id,node_id,revision,model):
    row=find(db,team_id)
    graph=nodes(db,row["id"])
    node=graph.get(node_id)
    if not node or row["revision"]!=revision or not ready(academy,row,node,graph):
        raise Problem("Состояние графа изменилось.",409)
    rows=attempts(db,row["id"])
    spend=totals(rows)
    selected=choose(academy,db,row,node,spend,rows)
    if not selected or selected["model"]!=model:
        raise Problem("План исполнителя изменился. Обновите отчёт команды.",409)
    return row,node,selected,spend


def record_attempt(db,academy,row,node,key,model,size):
    db.execute("INSERT INTO team_attempts VALUES(?,?,?,?,?)",(key,row["id"],node["id"],
               router.group(academy.config.get(model,{}),model),size))
    acknowledge(db,academy,row,node,{"run":key},"running")


def recover(db,academy):
    for r in db.execute("""SELECT a.team,a.node,r.id FROM team_attempts a JOIN runs r ON r.id=a.run
        JOIN team_nodes n ON n.team=a.team AND n.id=a.node WHERE r.status='interrupted' AND n.status='running'""").fetchall():
        model_outcome(db,academy,r["team"],r["node"],r["id"])
    for r in db.execute("""SELECT n.team FROM team_nodes n JOIN teams t ON t.id=n.team
        JOIN selfdev_jobs j ON j.id=t.selfdev_id WHERE n.id='test' AND n.status='running' AND j.stage='prepared'""").fetchall():
        row=find(db,r[0])
        acknowledge(db,academy,row,nodes(db,row["id"])["test"],{"reason":"Проверка прервана, нужен ручной запуск."},"pending")
        cancel_descendants(db,academy,row)


def status(academy,row,graph):
    if any(n["status"]=="running" for n in graph.values()):
        return "running"
    if row["stopped"]:
        return "stopped"
    tail=list(graph.values())[-1]
    if tail["status"] in TERMINAL and tail["kind"]!="dynamic_propose":
        return tail["status"]
    if academy.clock()>=datetime.fromisoformat(row["deadline"]):
        return "expired"
    return "waiting"


def compare(row,graph,node):
    options=[graph[n]["result"] for n in node["needs"]]
    truth=json.loads(row["expected"])
    if row["spec"]["strategy"]=="council":
        answers=[opt["ids"] for opt in options]
        passing=[i for i,ids in enumerate(answers) if grade(truth,{"ids":ids})[0]]
        return {"ids":answers[passing[0]] if passing else None,"contradiction":answers[0]!=answers[1],
                "passing":passing,"decided_by":"ids/v1","operator_required":not passing}
    if any(not isinstance(opt["ids"],list) for opt in options):
        return {"ids":None,"operator_required":True}
    return {"ids":[i for opt in options for i in opt["ids"]],"operator_required":False}


def local_step(academy,key,node_id,revision):
    with academy.transaction() as db:
        row=find(db,key)
        graph=nodes(db,row["id"])
        node=graph.get(node_id)
        if (not node or row["revision"]!=revision or not ready(academy,row,node,graph)
                or node["kind"] in ("solve","design","memory","test") or academy.cancel.is_set()):
            raise Problem("Локальный этап недоступен или план устарел.",409)
        kind=node["kind"]
        result={}
        outcome="done"
        if kind=="architecture":
            job=selfdev.register(db,academy,row["spec"]["project"])
            db.execute("UPDATE teams SET selfdev_id=? WHERE id=?",(job,row["id"]))
            result={"experiment":job}
        elif kind=="security":
            job=selfdev.find(db,row["selfdev_id"])
            selfdev.proposal(json.loads(job["candidate"]))
            result={"policy":"single-grade-ast/v1"}
        elif kind=="audit":
            job=selfdev.find(db,row["selfdev_id"])
            report=json.loads(job["report"])
            result={"accepted":report["accepted"],"candidate_sha":report["candidate_sha"],
                    "harness_sha256":report["harness_sha256"]}
        elif kind=="compare":
            result=compare(row,graph,node)
        elif kind=="verify":
            parent=graph[node["needs"][0]]["result"]
            ids=parent.get("ids")
            expected=json.loads(row["expected"])
            passed,_=grade(expected,{"ids":ids})
            issue=engine.issue(expected,{"ids":ids})
            score=metrics(expected,{"ids":ids},0,passed)
            result={"ids":ids if passed else None,"passed":passed,"critical":issue in ("format","selection"),
                    "issue":issue,"quality":score["quality"],"requirements":score["requirements"],
                    "operator_required":not passed}
            outcome="done" if passed else "failed"
        acknowledge(db,academy,row,node,result,outcome)
        cancel_descendants(db,academy,row)
    return {"status":outcome,"result":result}


def lab_outcome(db,academy,key,report):
    row=find(db,key)
    node=nodes(db,key)["test"]
    valid=report["accepted"] and not stopped(row,node)
    acknowledge(db,academy,row,node,{"accepted":valid,"experiment":row["selfdev_id"]},
                "done" if valid else "cancelled" if stopped(row,node) else "failed")
    cancel_descendants(db,academy,row)


def lab_start(db,academy,key,revision,job_id):
    row=find(db,key)
    graph=nodes(db,key)
    node=graph["test"]
    if row["selfdev_id"]!=job_id or row["revision"]!=revision or not ready(academy,row,node,graph):
        raise Problem("Проверка команды недоступна.",409)
    academy.team_cancel.clear()
    acknowledge(db,academy,row,node,{"experiment":job_id},"running")
    remaining=(datetime.fromisoformat(row["deadline"])-academy.clock()).total_seconds()
    return router.Stops(academy.cancel,academy.team_cancel,Deadline(academy,remaining))


class Deadline:
    def __init__(self,academy,seconds):
        self.academy=academy
        self.at=academy.clock()+timedelta(seconds=seconds)

    def is_set(self):
        return self.academy.clock()>=self.at


def step(academy,req):
    key=router.key(req.get("id"))
    node_id=req.get("node")
    rev=req.get("revision")
    if not isinstance(node_id,str) or type(rev) is not int:
        raise Problem("Укажите этап и текущую ревизию.")
    with closing(academy.connect()) as db:
        row=find(db,key)
        graph=nodes(db,key)
        node=graph.get(node_id)
        if not node:
            raise Problem("Этап не найден.",404)
        if row["spec"]["strategy"]=="workspace":
            raise Problem("Используйте операторский API рабочего пространства.",409)
        job_id=row["selfdev_id"]
    if node["kind"]=="test":
        return selfdev.run_checks(academy,job_id,team=(key,rev))
    if node["kind"] not in ("solve","design"):
        return local_step(academy,key,node_id,rev)
    run=router.key(req.get("run"))
    spec=row["spec"]
    model=req.get("model")
    if not isinstance(model,str):
        raise Problem("Укажите модель из плана.")
    payload=dict(id=run,model=model,role=node["role"],level=spec["level"],project=spec["project"])
    if node["kind"]=="design":
        payload.update(mode="selfdev",job_role="teacher",selfdev_job=job_id)
    else:
        payload.update(mode="team",module=spec["module"])
    return academy.run(payload,team=(key,node_id,rev))


def stop(academy,req):
    group=req.get("group")
    if group is not None and group=="main":
        raise Problem("Для остановки руководящего направления остановите всю команду.")
    with academy.transaction() as db:
        row=find(db,req.get("id"))
        graph=nodes(db,row["id"])
        if group is not None and group not in {g for n in graph.values() for g in n.get("lineage",[n["group"]])}:
            raise Problem("Неизвестная подкоманда.")
        if status(academy,row,graph) in ("done","failed","stopped","cancelled"):
            raise Problem("Команда завершена.",409)
        if group is not None and row["stop_group"] not in (None,group):
            raise Problem("Одна подкоманда уже остановлена. Доступна остановка всей команды.",409)
        if group is None:
            row["stopped"]=1
        else:
            row["stop_group"]=group
        db.execute("UPDATE teams SET stopped=?,stop_group=?,revision=revision+1 WHERE id=?",
                   (row["stopped"],row["stop_group"],row["id"]))
        if row["spec"].get("workflow")!="dynamic" and any(n["status"]=="running" and stopped(row,n) for n in graph.values()):
            academy.team_cancel.set()
        cancel_descendants(db,academy,row)
        event(db,academy,row["id"],"stop",group or "Вся команда")
    return {"id":row["id"],"group":group}


def approve(academy,req):
    key=router.key(req.get("id"))
    note=string(req.get("note"),600)
    verdict=req.get("verdict","approved")
    if verdict not in ("approved","rejected"):
        raise Problem("Выберите утверждение или отклонение.")
    with academy.transaction() as db:
        row=find(db,key)
        graph=nodes(db,key)
        if row["spec"]["strategy"]=="workspace":
            raise Problem("Используйте операторский API рабочего пространства.",409)
        if row["spec"]["strategy"]=="selfdev":
            node=graph["memory"]
            if not ready(academy,row,node,graph):
                raise Problem("Сначала завершите независимую проверку.",409)
            saved=selfdev.decision(db,academy,row["selfdev_id"],verdict,note,team=key)
            acknowledge(db,academy,row,node,saved,"done" if verdict=="approved" else "failed")
            memory=saved["memory"]
        else:
            if graph["verify"]["status"]!="done" or row["memory_id"] or verdict!="approved":
                raise Problem("Нужен успешный итог без предыдущего утверждения.",409)
            spec=row["spec"]
            body=(f"Для модуля {spec['module']} уровня {spec['level']} подтверждён "
                  f"проверяемый процесс {spec['strategy']}. Результат принят детерминированной рубрикой.")
            memory=db.execute("""INSERT INTO memory(family,version,scope,owner,category,body,origin,status,checked_by,created)
                VALUES(?,1,'project',?,'method',?,?,'verified',?,?)""",
                (key,spec["project"],body,"team:"+key,"Оператор: "+note[:200],academy.clock().isoformat())).lastrowid
        db.execute("UPDATE teams SET memory_id=?,revision=revision+1 WHERE id=?",(memory,key))
        event(db,academy,key,verdict,note)
    return {"id":key,"memory":memory}


def report(academy,key,db=None):
    if db is None:
        with closing(academy.connect()) as connection:
            connection.execute("BEGIN")
            return report(academy,key,db=connection)
    row=find(db,key)
    graph=nodes(db,key)
    calls=attempts(db,key)
    spend=totals(calls)
    paused=academy.cancel.is_set()
    for n in graph.values():
        n["ready"]=not paused and ready(academy,row,n,graph)
        if n["ready"] and n["kind"] in ("solve","design","workspace_plan"):
            candidate=choose(academy,db,row,n,spend,calls)
            n["model"]=candidate["model"] if candidate else None
        n.pop("snapshot",None)
    events=[dict(r) for r in db.execute("SELECT at,action,detail FROM team_events WHERE team=? ORDER BY id",(key,))]
    context_hits={}
    for call in calls:
        call["context"]=json.loads(call["context"])
        if call["status"] in ("passed","failed"):
            for mid in call["context"]:
                count=context_hits.setdefault(mid,{"used":0,"passed":0})
                count["used"]+=1
                count["passed"]+=int(call["status"]=="passed")
    return dict(id=key,spec=row["spec"],revision=row["revision"],deadline=row["deadline"],status=status(academy,row,graph),
                nodes=list(graph.values()),calls=calls,totals=spend,events=events,context_usage=context_hits,
                experiment=row["selfdev_id"],memory=row["memory_id"],arm=row["arm"])


def directory(db,now,workspace=False):
    return [dict(r) for r in db.execute("""SELECT id,created,revision,arm,suite,memory_id,
        CASE WHEN EXISTS(SELECT 1 FROM team_nodes WHERE team=teams.id AND status='running') THEN 'running'
             WHEN stopped=1 THEN 'stopped'
             WHEN final_status IN ('done','failed','cancelled') AND NOT (
               coalesce(json_extract(spec,'$.workflow'),'')='dynamic' AND NOT EXISTS(
                 SELECT 1 FROM dynamic_plans WHERE task=teams.id AND approved IS NOT NULL)) THEN final_status
             WHEN deadline<=? THEN 'expired' ELSE 'waiting' END status,
        json_extract(spec,'$.strategy') strategy,json_extract(spec,'$.project') project,json_extract(spec,'$.goal') goal
        FROM (SELECT teams.*,
          (SELECT status FROM team_nodes WHERE team=teams.id ORDER BY coalesce(json_extract(plan,'$.ordinal'),rowid) DESC LIMIT 1) final_status
          FROM teams WHERE (json_extract(spec,'$.strategy')='workspace')=?
          ORDER BY rowid DESC LIMIT 80) teams""",(now.isoformat(),workspace))]


def make_suite(academy,req):
    key=router.key(req.get("id"))
    cheaper=req.get("models")
    strong=req.get("strong")
    if not isinstance(cheaper,list) or len(cheaper)!=2 or any(not isinstance(m,str) for m in cheaper) or not isinstance(strong,str) or strong in cheaper:
        raise Problem("Укажите два сравниваемых профиля и отдельную сильную модель.")
    room={k:req[k] for k in ("role","module","level","project","goal","max_calls","max_cost_micro","max_tokens","max_seconds","context_bytes","explore") if k in req}
    plans={
        "A":dict(models=cheaper[:1],strategy="direct",experience=False),
        "B":dict(models=cheaper[:1],strategy="direct",experience=True),
        "C":dict(models=cheaper,strategy="council",experience=False),
        "D":dict(models=cheaper,strategy="council",experience=True),
        "E":dict(models=[strong],strategy="direct",experience=False),
    }
    configs={arm:settings(academy,room|cfg) for arm,cfg in plans.items()}
    with academy.transaction() as db:
        old=db.execute("SELECT arm,spec FROM teams WHERE suite=?",(key,)).fetchall()
        if old:
            if {r[0]:json.loads(r[1]) for r in old}!=configs:
                raise Problem("UUID серии занят.",409)
        else:
            db.execute("INSERT INTO team_suites VALUES(?,?)",(key,academy.clock().isoformat()))
            spec=configs["A"]
            data=exercise(spec["role"],True,level=spec["level"],holdout=True,module=spec["module"])
            for arm,cfg in configs.items():
                insert(db,academy,str(uuid.uuid5(uuid.UUID(key),arm)),cfg,data,key,arm)
    return {"id":key,"teams":{arm:str(uuid.uuid5(uuid.UUID(key),arm)) for arm in plans}}


def suite_report(academy,key):
    key=router.key(key)
    with closing(academy.connect()) as db:
        rows=db.execute("SELECT id,arm,payload FROM teams WHERE suite=? ORDER BY arm",(key,)).fetchall()
    if not rows:
        raise Problem("Серия не найдена.",404)
    arms={}
    for r in rows:
        result=report(academy,r["id"])
        final=next(n for n in result["nodes"] if n["id"]=="verify")
        arms[r["arm"]]=dict(team=r["id"],status=result["status"],metrics=final["result"],totals=result["totals"])
    return dict(id=key,input_sha256=hashlib.sha256(rows[0]["payload"].encode()).hexdigest(),arms=arms)
