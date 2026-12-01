import threading
import time
import json
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import operator, control_center, admission, api_manager, orchestration, providers, engine, trials, modules, factory, spending, router, router_context, selfdev, teams
from .curriculum import LESSONS, assignment, exercise, grade, solve
from .learning import RECENT_MEMORY_POLICY, migrate, context_for, metrics, observations, record_event, comparison
from .management import Problem, string
from .storage import Storage

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
 id TEXT PRIMARY KEY, role TEXT NOT NULL, mode TEXT NOT NULL, model TEXT NOT NULL,
 source TEXT NOT NULL, label TEXT NOT NULL, day TEXT NOT NULL, started TEXT NOT NULL,
 status TEXT NOT NULL, units INTEGER NOT NULL, metering TEXT NOT NULL,
 skill_used INTEGER, payload TEXT NOT NULL, answer TEXT, note TEXT, finished TEXT
);
CREATE TABLE IF NOT EXISTS skills (
 id INTEGER PRIMARY KEY, role TEXT NOT NULL, source TEXT NOT NULL, label TEXT NOT NULL,
 version INTEGER NOT NULL, method TEXT NOT NULL, created_run TEXT NOT NULL REFERENCES runs(id),
 verified_run TEXT REFERENCES runs(id), UNIQUE(role, source, version)
);
CREATE INDEX IF NOT EXISTS runs_day ON runs(day);
"""


def now():
    return datetime.now(timezone.utc)


def integer(name, default, low, high):
    n = int(os.getenv(name, default))
    if not low <= n <= high:
        raise ValueError(f"{name} вне диапазона {low}–{high}.")
    return n


class Academy:
    def __init__(self, folder, clock=now):
        self.path = Path(folder) / "academy.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.storage = Storage(self.path.parent)
        self.clock = clock
        self.zone = ZoneInfo(os.getenv("ACADEMY_TZ", "Asia/Novosibirsk"))
        self.daily = integer("ACADEMY_DAILY_TOKENS", 16000, 1, 100000000)
        self.output = integer("ACADEMY_MAX_OUTPUT", 384, 16, 8192)
        self.parallel = integer("ACADEMY_DYNAMIC_PARALLEL",1,1,8)
        self.timeout = integer("ACADEMY_TIMEOUT", 45, 1, 300)
        self.registry_lock=threading.RLock()
        self.legacy_config=providers.configurations()
        self.registry_state=(self.legacy_config,providers.registry(self.legacy_config))
        legacy_budget={p["daily_usd_micro"] for p in self.legacy_config.values() if p["enabled"] and p["metered_remote"]}
        self.farm_money=next(iter(legacy_budget),integer("ACADEMY_FARM_DAILY_USD_MICRO",1000000,1,10**11))
        self.farm_monthly=integer("ACADEMY_FARM_MONTHLY_USD_MICRO",10000000,1,10**12)
        self.cancel = threading.Event()
        self.network_cancel = threading.Event()
        self.route_cancel = threading.Event()
        self.team_cancel = threading.Event()
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.storage.guard(), self.transaction() as db:
            migrate(db,self.storage)
            if db.execute("SELECT paused FROM switches").fetchone()[0]:
                self.cancel.set()
            if db.execute("PRAGMA user_version").fetchone()[0] >= 13 and control_center.gate(db):
                self.network_cancel.set()

        api_manager.reload(self)

    @property
    def config(self):
        return self.registry_state[0]

    @property
    def models(self):
        return self.registry_state[1]

    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self):
        with self.registry_lock, closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def recover(self):
        # Вызывается только владельцем межпроцессной блокировки сервера.
        from . import workspaces
        with self.storage.guard(), self.transaction() as db:
            self.storage.prune(db,staging=True)
            workspaces.recover(db,self)
            interrupted = db.execute("""UPDATE runs SET status='interrupted', finished=?, note='Сервер был остановлен. Запрос не повторялся.'
                          WHERE status='running'""", (self.clock().isoformat(),))

            api_manager.recover(db,self)
            control_center.recover(db)
            selfdev.recover(db,self)
            teams.recover(db,self)
            if interrupted.rowcount:
                record_event(db,self.clock(),"recover",f"Прервано занятий: {interrupted.rowcount}")

    def info(self):
        day = self.clock().astimezone(self.zone).date().isoformat()
        with closing(self.connect()) as db:
            overview = operator.summary(db,self.clock().isoformat())
            runs = [dict(r) for r in db.execute("SELECT id,role,mode,model,label,status,started,units,metering,skill_used,note,level,module,job_role,baseline,retry_of,metrics FROM runs ORDER BY rowid DESC LIMIT 100")]
            for item in runs:
                if item["mode"] in ("trial","routed","selfdev","team","cycle"): item["note"]="Отчёт доступен в Self-Development." if item["mode"]=="selfdev" else "Закрытое контрольное задание."
            skills = [dict(r) for r in db.execute("SELECT * FROM skills ORDER BY id DESC LIMIT 200")]
            usage = db.execute("SELECT coalesce(sum(units),0) FROM runs WHERE day=?", (day,)).fetchone()[0]
            counts = dict(db.execute("SELECT status,count(*) FROM runs GROUP BY status").fetchall())
            def rows(sql, args=()):
                return [dict(r) for r in db.execute(sql,args)]
            memory = rows("SELECT * FROM memory ORDER BY id DESC LIMIT 300")
            programs = {r["role"]:dict(r) for r in db.execute("SELECT * FROM programs")}
            for role,lesson in LESSONS.items():
                programs.setdefault(role,dict(role=role,goal=lesson[2],level=1,module="base"))
            competencies = rows("""SELECT role,module,level,label,model,json_extract(environment,'$.revision') revision,
                json_extract(environment,'$.evidence') evidence,count(*) attempts,sum(status='passed') passed,
                coalesce(sum(json_extract(metrics,'$.errors')),0) rubric_errors
                FROM runs WHERE mode='exam' AND status IN ('failed','passed') GROUP BY role,module,level,source,revision,evidence""")
            events = rows("SELECT * FROM events ORDER BY id DESC LIMIT 100")
            paused = bool(db.execute("SELECT paused FROM switches").fetchone()[0])
            pairs = rows("""SELECT a.id baseline,b.id followup,a.role,a.level,a.model,a.label,
                a.project,a.module,a.metrics before_metrics,b.metrics after_metrics,a.units before_tokens,b.units after_tokens,
                a.metering before_meter,b.metering after_meter,b.skill_id
                FROM runs a LEFT JOIN runs b ON b.baseline=a.id AND b.status IN ('passed','failed')
                WHERE a.mode='baseline' AND a.status IN ('passed','failed') ORDER BY a.rowid DESC LIMIT 100""")
            for pair in pairs:
                pair["verdict"] = comparison(json.loads(pair["before_metrics"]),json.loads(pair["after_metrics"]) if pair["after_metrics"] else None)
            series=trials.recent(db,self)
            examples=rows("SELECT run,rights,basis,approved FROM examples ORDER BY rowid DESC LIMIT 100")
            tools=rows("SELECT * FROM tool_versions ORDER BY id DESC")
            development=rows("SELECT id,title,project,stage,created,memory FROM selfdev_jobs ORDER BY rowid DESC LIMIT 80")
            suggestions=rows("SELECT * FROM source_proposals ORDER BY id DESC LIMIT 50")
            team_directory=teams.directory(db,self.clock())
            workspace_directory=teams.directory(db,self.clock(),workspace=True)
            limits = {}
            for name,c in self.config.items():
                used=db.execute("SELECT coalesce(sum(units),0) FROM runs WHERE model=? AND day=?",(name,day)).fetchone()[0]
                cooldown=db.execute("SELECT until_at FROM cooldowns WHERE provider=?",(name,)).fetchone()
                limits[name]=dict(daily=min(self.daily,c.get("daily",self.daily)),used=used,interval=c.get("interval",0),
                    timeout=min(self.timeout,c.get("timeout",self.timeout)),output=min(self.output,c.get("output",self.output)),
                    cooldown=cooldown[0] if cooldown else None,money_limit=c.get("daily_usd_micro"),
                    money_used=db.execute("SELECT coalesce(sum(cost_micro),0) FROM runs WHERE day=?",(day,)).fetchone()[0])
        return dict(overview=overview,provider_manager=api_manager.summary(self),control_center=control_center.view(self),roles={k: dict(zip(("name","focus","lesson","rule"), v)) for k,v in LESSONS.items()}, models=self.models,
                    runs=runs, skills=skills, counts=counts, programs=programs, memory=memory, competencies=competencies,
                    events=events, paused=paused, development=development, teams=team_directory, workspaces=workspace_directory,
                    storage_limits=dict(file=self.storage.file_limit,count=self.storage.count_limit,workspace=self.storage.workspace_limit), tools=tools, source_proposals=suggestions, series=series, examples=examples, modules={r:modules.catalog(r) for r in LESSONS}, comparisons=pairs, limits=limits, budget=dict(used=usage, limit=self.daily, output=self.output, timeout=self.timeout, timezone=str(self.zone)))

    def run_detail(self, key):
        with closing(self.connect()) as db:
            r = db.execute("SELECT * FROM runs WHERE id=?", (key,)).fetchone()
            if not r:
                raise Problem("Занятие не найдено.", 404)
            result = dict(r)
            result["payload"] = json.loads(result["payload"])
            result["answer"] = json.loads(result["answer"]) if result["answer"] else None
            result["assignment"] = factory.SPEC if result["mode"]=="factory_design" else selfdev.SPEC if result["mode"]=="selfdev" else "Динамическое поручение" if result["mode"]=="dynamic" else assignment(result["role"],result["payload"])
            result["context"] = json.loads(result["context"])
            result["metrics"] = json.loads(result["metrics"]) if result["metrics"] else None
            result["expected"] = solve(result["role"], result["payload"]) if result["mode"] not in ("factory_design","selfdev","workspace_plan","dynamic") else None
            if result["mode"] in ("trial","routed","team","workspace_plan","dynamic","cycle"):
                # Оператор видит оценки. Материалы закрытой серии остаются в локальном аудите.
                result.update(payload={},answer=None,expected=None,note="Закрытое контрольное задание.")
            return result

    def run(self, req, *, routed=None, team=None, diagnostic=None, cycle=None):
        trial=None
        if req.get("slot") is not None:
            if set(req)-{"id","slot"}:
                raise Problem("Параметры испытания заданы планом серии.")
            with closing(self.connect()) as read:
                trial=trials.slot(read,req["slot"])
            req=dict(req,role=trial["role"],mode="trial",model=trial["model"],project=trial["project"],
                     module=trial["module"],level=trial["level"],job_role="executor")
        configs,models=self.registry_state
        role, mode, model = (req.get(k) for k in ("role","mode","model"))
        if not all(isinstance(x,str) for x in (role, mode, model)) or role not in LESSONS or mode not in ("practice","exam","baseline","followup","diagnostic","trial","factory_design","routed","selfdev","team","workspace_plan","dynamic","cycle") or model not in models:
            raise Problem("Проверьте роль, режим занятия и модель.")
        if (mode=="cycle")!=(cycle is not None):
            raise Problem("Запускайте этап из учебной сессии.")
        if (mode=="routed")!=(routed is not None):
            raise Problem("Используйте маршрут задачи для управляемого запуска.")
        if mode in ("team","workspace_plan","dynamic") and team is None:
            raise Problem("Запускайте модель из графа команды.")
        module=req.get("module","base")
        job_role=req.get("job_role","executor")
        if not isinstance(module,str) or module not in modules.catalog(role) or job_role not in models[model]["model_roles"] or (mode=="trial" and trial is None):
            raise Problem("Проверьте модуль и роль модели.")
        try:
            key = str(uuid.UUID(str(req.get("id"))))
        except ValueError:
            raise Problem("Требуется идентификатор запуска UUID.") from None
        label=models[model]["label"]
        config=configs.get(model,{})
        source = config.get("source","simulator")
        project = string(req.get("project","AI Academy"),100)
        signature = json.dumps({k:req.get(k) for k in ("level","retry_of","baseline","project","skill_id")},sort_keys=True)
        if module!="base" or job_role!="executor" or trial is not None:
            signature=json.dumps([signature,module,job_role,req.get("slot")])
        need=None
        if mode=="factory_design":
            if job_role!="teacher":
                raise Problem("Для проекта инструмента выберите функцию учителя.")
            need=string(req.get("need"),600)
            signature=json.dumps([signature,need])
        job_id=None
        if mode=="selfdev":
            if role not in selfdev.ROLES or job_role!="teacher":
                raise Problem("Для проектирования требуется профиль учителя и инженерная специализация.")
            job_id=router.key(req.get("selfdev_job"))
            signature=json.dumps([signature,job_id])
        requested_tool=req.get("tool")
        if requested_tool is not None:
            if requested_tool!="active" or mode!="practice" or module!="revision":
                raise Problem("Инструмент доступен в практике приёмки изменений.")
            signature=json.dumps([signature,requested_tool])
        if routed is not None:
            signature=json.dumps([signature,routed,req["position"]])
        if diagnostic is not None:
            signature=json.dumps([signature,"diagnostic-plan",diagnostic])
        if cycle is not None:
            signature=json.dumps([signature,"academy-cycle",cycle,model])
        if team is not None:
            signature=json.dumps([signature,team])
        env=trials.environment(self,model)
        stop_signal=router.Stops(self.cancel,self.route_cancel) if routed is not None else self.cancel
        if mode=="dynamic":
            signature=json.dumps([signature,model])
            stop_signal=orchestration.Stop(self,*team[:2])
        elif team:
            stop_signal=router.Stops(self.cancel,self.team_cancel)
        with self.transaction() as db:
            prior = db.execute("SELECT role,mode,source,status,request_key FROM runs WHERE id=?", (key,)).fetchone()
            if prior:
                if tuple(prior)[:3] != (role,mode,source) or (prior["request_key"] and prior["request_key"] != signature):
                    raise Problem("Идентификатор уже относится к другому занятию.",409)
                return {"id":key,"status":prior["status"]}
            cycle_plan=None
            if model!="simulator":
                if control_center.gate(db):
                    raise Problem("Внешние вызовы остановлены оператором.",409)
                stop_signal=control_center.ExternalStop(stop_signal,self.network_cancel)
            if cycle:
                cycle_plan=control_center.authorize(db,self,cycle,model)
                stop_signal=control_center.Stop(self,cycle_plan[0]["id"],stop_signal)
            if diagnostic is not None and (mode!="diagnostic" or api_manager.encode(trials.environment(self,model))!=diagnostic):
                raise Problem("Профиль изменился. Подготовьте новый план диагностики.",409)
            if config.get("managed"):
                if self.config.get(model) is not config:
                    raise Problem("Профиль обновился. Подтвердите новый запрос.",409)
                api_manager.require(db,model,config)
                stop_signal=api_manager.Stop(self,model,config,stop_signal)
            if mode!="dynamic":
                admission.require(db,self,mode,model)
            if db.execute("SELECT 1 FROM selfdev_jobs WHERE stage='checking'").fetchone():
                raise Problem("Выполняется проверка Self-Development.",409)
            if db.execute("SELECT paused FROM switches").fetchone()[0]:
                raise Problem("Запуски остановлены оператором.",409)
            if not self.models[model]["enabled"]:
                raise Problem("Для удалённого API требуется подтверждение в конфигурации.",403)
            scenario="orchestration" if mode=="dynamic" else "workspace" if mode=="workspace_plan" else "selfdev" if job_id else "team" if team else "router" if routed is not None else "factory" if need is not None else "academy"
            if model!="simulator" and scenario not in config["scenarios"]:
                raise Problem("Сценарий не разрешён в профиле API.",403)
            team_plan=None
            if mode=="dynamic":
                team_row,team_node,team_plan,team_spend=orchestration.authorize(db,self,team,model,key)
                admission.require(db,self,mode,model,team_row,team_node)
            elif team:
                team_row,team_node,team_plan,team_spend=teams.plan_model(self,db,*team,model)
                self.team_cancel.clear()
            route_plan=None
            if routed is not None:
                route_task=router.task_at(db,routed)
                _,route_plan,_=router.select(self,db,route_task)
                if not route_plan or route_plan["model"]!=model or route_plan["position"]!=req["position"]:
                    raise Problem("План изменился. Запросите текущий план задачи.",409)
                self.route_cancel.clear()
            program = db.execute("SELECT level,goal,module FROM programs WHERE role=?",(role,)).fetchone()
            level = req.get("level",program[0] if program else 1)
            if type(level) is not int or level not in (1,2,3):
                raise Problem("Уровень должен быть от 1 до 3.")
            start = self.clock()
            local = start.astimezone(self.zone)
            day = local.date().isoformat()
            timeout = min(self.timeout,config.get("timeout",self.timeout))
            output = min(self.output,config.get("output",self.output))
            if model != "simulator":
                until=router.pause_at(db,config,model,start)
                if until:
                    raise Problem("Действует пауза провайдера до "+until,429)
                opening,closing_hour=config["hours"]
                if not opening <= local.hour < closing_hour:
                    raise Problem(f"Профиль доступен с {opening:02d}:00 до {closing_hour:02d}:00 по времени академии.",409)
                closing_time=local.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(hours=closing_hour)
                timeout = min(timeout, int((closing_time-local).total_seconds()))
                if timeout < 1:
                    raise Problem("Учебное окно завершилось.",409)
            skill = db.execute("SELECT * FROM skills WHERE role=? AND module=? AND active=1",(role,module)).fetchone()
            target_skill = req.get("skill_id")
            if target_skill is not None and (type(target_skill) is not int or mode!="exam"):
                raise Problem("Выбор черновика доступен для экзамена.")
            if mode=="exam":
                skill = db.execute("""SELECT s.* FROM skills s JOIN runs r ON r.id=s.created_run
                    WHERE s.role=? AND s.module=? AND r.level=? AND (? IS NULL OR s.id=?)
                    AND coalesce(json_extract(r.environment,'$.evaluation_kind'),'model')!='fixture' ORDER BY s.id DESC LIMIT 1""",(role,module,level,target_skill,target_skill)).fetchone()
                if not skill:
                    raise Problem("Для экзамена нужен новый черновик с практики этого уровня.",409)
            memory = context_for(db,role,project)
            data = {} if mode=="dynamic" else exercise(role,mode!="practice",level=level,holdout=mode!="practice",module=module)
            controls = {"output": output, "timeout": timeout, "grader": "ids/v1", "generator": "academy/3"}

            controls.update(environment=env,module=module)
            correction = None
            retry_of, baseline = req.get("retry_of"),req.get("baseline")
            if any(x is not None and not isinstance(x,str) for x in (retry_of,baseline)):
                raise Problem("Ожидается идентификатор занятия.")
            if retry_of:
                old = db.execute("SELECT * FROM runs WHERE id=?",(retry_of,)).fetchone()
                if not old or old["module"]!=module or old["project"]!=project or mode!="practice" or (old["role"],old["source"],old["level"],old["mode"])!=(role,source,level,"practice") or old["status"] not in ("failed","interrupted","stopped","error"):
                    raise Problem("Повтор доступен для незавершённой или ошибочной практики той же роли, модели и уровня.",409)
                data = json.loads(old["payload"])
                data.pop("tool_observations",None)
                correction = old["note"]
            if baseline and mode!="followup":
                raise Problem("Парный замер доступен только после базового.")
            if mode in ("baseline","diagnostic","cycle"):
                skill, memory = None,[]
            if mode=="followup":
                old = db.execute("SELECT * FROM runs WHERE id=?",(baseline,)).fetchone()
                if not old or old["module"]!=module or old["project"]!=project or old["mode"]!="baseline" or old["status"] not in ("passed","failed") or (old["role"],old["source"],old["level"])!=(role,source,level):
                    raise Problem("Выберите завершённый базовый замер этой роли, уровня и модели.",409)
                if not skill or not skill["verified_run"]:
                    raise Problem("После обучения требуется утверждённый навык.",409)
                if db.execute("SELECT 1 FROM runs WHERE baseline=? AND status IN ('passed','failed')",(baseline,)).fetchone():
                    raise Problem("Для этого контроля уже есть парный замер.",409)
                if not db.execute("SELECT 1 FROM practice_evidence e JOIN runs t ON t.id=e.run JOIN runs b ON b.id=? WHERE e.skill=? AND t.project=b.project AND t.level=b.level AND t.rowid>b.rowid",
                                  (baseline,skill["id"])).fetchone():
                    raise Problem("Нужен навык из практики, пройденной после базового замера.",409)
                if {k:v for k,v in json.loads(old["controls"]).items() if k!="memory_policy"}!=controls:
                    raise Problem("Изменились параметры контроля. Нужен новый базовый замер.",409)
                data = json.loads(old["payload"])
            if trial is not None:
                if timeout!=env["timeout"]:
                    raise Problem("До закрытия окна осталось меньше зафиксированного тайм-аута.",409)
                data,skill,memory=trials.inputs(db,self,trial)
            tool=None
            if requested_tool:
                found=db.execute("SELECT id FROM tool_versions WHERE active=1").fetchone()
                tool=factory.get(db,found[0] if found else None,approved=True)
            elif trial is not None and trial["tool_version"] is not None and trial["arm"] in ("skill","full","previous"):
                tool=factory.get(db,trial["tool_version"],approved=True)
            if team_plan and mode=="team":
                data,memory,skill,tool=(team_plan[k] for k in ("data","memory","skill","tool"))
            if route_plan:
                data,memory,skill,tool,correction=(route_plan[k] for k in ("data","memory","skill","tool","correction"))
                remaining=(datetime.fromisoformat(route_task["deadline"])-self.clock()).total_seconds()
                timeout=min(timeout,remaining)
                if timeout<=0:
                    raise Problem("Срок задачи истёк.",409)
            if cycle_plan:
                session,unit,attempt,data,cycle_messages,preview=cycle_plan
                env=preview["environment"]
                controls.update(environment=env,wire_sha256=preview["wire_hash"],academy_stage=attempt["stage"],
                                skill=preview["skill"],tool=preview["tool"])
            expected=json.loads(trial["expected"]) if trial is not None and trial["expected"] is not None else [] if mode=="dynamic" else solve(role,data)
            tool_seconds=0
            if tool:
                tool_started=time.monotonic()
                data=dict(data,tool_observations=factory.observations(tool,data,stop_signal))
                tool_seconds=time.monotonic()-tool_started
            if mode=="practice" and not retry_of and not tool:
                recent=db.execute("""SELECT issue FROM runs WHERE role=? AND source=? AND project=? AND module=? AND level=?
                    AND mode IN ('diagnostic','exam','practice') AND status IN ('passed','failed') ORDER BY rowid DESC LIMIT 1""",
                    (role,source,project,module,level)).fetchone()
                if recent and recent["issue"]:
                    correction=engine.REMEDY.get(recent["issue"])
                    data=engine.remedial(role,module,level,recent["issue"],data)
                    expected=solve(role,data)
            messages = None if mode=="dynamic" else providers.messages(role,data,skill["method"] if skill else None,memory,correction,program["goal"] if program and mode=="practice" else None,job_role)
            if cycle_plan:
                messages=cycle_messages
            if mode=="dynamic":
                messages=team_plan["messages"]
                data={"task":team[0],"node":team[1],"version":team[2],"wire_sha256":team_plan["identity"]["sha256"]}
                skill,memory=team_plan["skill"],team_plan["memory"]
                controls["grader"]="dynamic-typed/v1"
                controls["wire_sha256"]=data["wire_sha256"]
                controls["routing"]=team_plan["reason"]
            if route_plan:
                messages=providers.messages(role,data,skill["method"] if skill else None,memory,correction,route_task["goal"])
            if team_plan and mode=="team":
                messages=providers.messages(role,data,skill["method"] if skill else None,memory,goal=team_row["spec"]["goal"],
                                            handoff=team_plan.get("handoff"))
            if mode=="workspace_plan":
                messages,data=team_plan["messages"],team_plan["data"]
                skill,memory=None,[]
            if need is not None:
                messages=factory.design_messages(need)
                data={"need":need}
                skill,memory=None,[]
            design_row=None
            if job_id:
                owner=db.execute("SELECT id FROM teams WHERE selfdev_id=?",(job_id,)).fetchone()
                if owner and (not team or owner[0]!=team[0]):
                    raise Problem("Патч запрашивается из графа команды.",409)
                design_row=selfdev.find(db,job_id)
                if design_row["project"]!=project:
                    raise Problem("Проект не совпадает с экспериментом.",409)
                messages,memory=selfdev.generate(db,design_row,role)
                data={"selfdev_job":job_id}
                skill=None
            controls["memory_policy"] = (
                router_context.RELEVANCE_POLICY if route_plan or mode in ("team","dynamic") else
                "engineering-recent/v1" if design_row else RECENT_MEMORY_POLICY if memory else "none")
            # Резерв до отправки. При неопределённом результате резерв остаётся списанным.
            input_bytes=len(team_plan["wire"].encode()) if mode=="dynamic" else len(json.dumps(messages,ensure_ascii=False).encode())
            units = 0 if model == "simulator" else input_bytes + 128 + output
            if units and config.get("context") and units>config["context"]:
                raise Problem("Резерв запроса не помещается в настроенное контекстное окно.",409)
            used = db.execute("SELECT coalesce(sum(units),0) FROM runs WHERE day=?", (day,)).fetchone()[0]
            if units and used + units > self.daily:
                raise Problem("Остатка дневного бюджета недостаточно для резерва запроса.",409)
            per_used = db.execute("SELECT coalesce(sum(units),0) FROM runs WHERE day=? AND model=?",(day,model)).fetchone()[0]
            if units and per_used+units>config.get("daily",self.daily):
                raise Problem("Недостаточный остаток бюджета выбранного API.",409)
            cost=spending.reserve(db,config,day,max(0,units-output),output,source=source,project=project,monthly=self.farm_monthly)
            if cycle_plan:
                timeout=min(timeout,control_center.guard(db,self,session,unit,units,cost,attempt["stage"]))
            if config.get("managed"):
                api_manager.reserve(db,self,config,model,project,day,units,cost)
            if route_plan:
                tally=router.totals(router.history(db,route_task))
                if tally["tokens"]+units>route_task["max_tokens"] or tally["cost_micro"]+cost>route_task["max_cost"]:
                    raise Problem("Бюджет задачи исчерпан до отправки запроса.",409)
                timeout=min(timeout,(datetime.fromisoformat(route_task["deadline"])-self.clock()).total_seconds())
                if timeout<=0:
                    raise Problem("Срок задачи истёк.",409)
            if team_plan:
                timeout=min(timeout,teams.reserve_check(self,team_row,team_spend,units,cost))
            db.execute("""INSERT INTO runs(id,role,mode,model,source,label,day,started,status,units,metering,skill_used,payload)
                        VALUES(?,?,?,?,?,?,?,?,'running',?,?,?,?)""",
                       (key,role,mode,model,source,label,day,start.isoformat(),units,"reserve" if units else "simulated",
                        skill["version"] if skill and mode!="dynamic" else None,json.dumps(data,ensure_ascii=False)))

            db.execute("UPDATE runs SET controls=?,project=?,level=?,retry_of=?,baseline=?,context=?,skill_id=?,request_key=? WHERE id=?",
                       (json.dumps(controls),project,level,retry_of,baseline,json.dumps([m["id"] for m in memory]),skill["id"] if skill else None,signature,key))
            db.execute("UPDATE runs SET module=?,job_role=?,slot=?,environment=?,prompt_hash=?,tool_version=?,cost_micro=? WHERE id=?",
                       (module,job_role,req.get("slot"),json.dumps(env),engine.digest(messages),tool["id"] if tool else None,cost,key))
            if cycle_plan:
                control_center.record(db,attempt,key)
            if route_plan:
                db.execute("INSERT INTO route_steps VALUES(?,?,?,?,?,?,?,?,?)",(key,route_task["id"],route_plan["part"],
                    route_plan["reason"],route_plan["provider"],route_plan["capacity"],input_bytes,json.dumps(memory,ensure_ascii=False),
                    json.dumps({"timeout":timeout,"output":output,"reserved_tokens":units,"reserved_cost_micro":cost})))
            if team_plan:
                teams.record_attempt(db,self,team_row,team_node,key,model,input_bytes)
            if cycle_plan:
                db.execute("UPDATE runs SET skill_id=?,tool_version=?,context=? WHERE id=?",
                           (preview["skill"],preview["tool"],json.dumps(preview["memory"]),key))
            if mode=="dynamic":
                db.execute("INSERT INTO model_leases VALUES(?,?,?)",(key,team[0],json.dumps(team_node["lineage"])))
                db.execute("UPDATE dynamic_previews SET used=? WHERE id=?",(start.isoformat(),key))
            if config.get("managed"):
                api_manager.record(db,config,key,model,project,day,units,cost)
            if config.get("interval"):
                interval_until=start+timedelta(seconds=config["interval"])
                db.execute("INSERT OR REPLACE INTO cooldowns VALUES(?,?)",(model,interval_until.isoformat()))
                if route_plan or team_plan or config.get("managed"):
                    router.defer_provider(db,router.group(config,model),interval_until)
                    if mode=="dynamic" or config.get("managed"):
                        for bucket in (config.get("endpoint_group"),admission.credential_scope(config)):
                            if bucket:
                                router.defer_provider(db,bucket,interval_until)
            if design_row:
                selfdev.event(db,self,job_id,role,"design_started","Запрос проекта · "+key)
            record_event(db,start,"start",f"{role} · {mode} · {key}")
        began = time.monotonic()
        cooldown = 0
        protocol_error=None
        http_status=None
        measured = None

        candidate=None
        answer = None
        usage = None
        try:
            reply = providers.invoke(dict(model=model, role=role, data=data, messages=messages, output_limit=output, timeout=timeout, config=config, cancel=stop_signal, factory_design=need is not None, workspace_fixture=team_plan["fixture"] if mode in ("workspace_plan","dynamic") else None, wire_hash=controls.get("wire_sha256") if mode in ("dynamic","cycle") else None, selfdev_base=design_row["base"] if design_row and model=="simulator" else None))
            answer, usage = reply["answer"], reply["usage"]
            passed,note = grade(expected,answer) if mode not in ("workspace_plan","dynamic") else (isinstance(answer,dict),"Предложение модели сохранено для проверки контракта.")
            if design_row:
                try:
                    candidate=selfdev.proposal(answer)
                    passed,note=True,"Кандидат подготовлен."
                except Problem as exc:
                    passed,note=False,str(exc)
            if need is not None:
                try:
                    factory.validate(answer)
                    candidate=answer
                    passed,note=True,"Подготовлен черновик программы. Требуются испытания и утверждение."
                except ValueError:
                    passed,note=False,"Ответ не соответствует языку line-delta/v1."
            if passed and cycle_plan and attempt["stage"]=="teach" and not control_center.valid_method(answer):
                passed,note=False,"Требуется воспроизводимая методика без идентификаторов упражнений."
            if passed and mode == "practice":
                method = answer.get("method")
                if not isinstance(method,str) or not 1 <= len(method.strip()) <= 800:
                    passed,note = False,"Для новой версии нужна непустая инструкция длиной до 800 символов."
            status = "passed" if passed else "failed"
            measured = metrics(expected,answer,tool_seconds+time.monotonic()-began,passed) if need is None and not design_row and mode not in ("workspace_plan","dynamic") else None
        except providers.Unavailable as exc:
            http_status=exc.status
            status,note="error",str(exc)
            if exc.status in (429,503):
                cooldown = exc.delay
        except providers.ProtocolError as exc:
            status,note,protocol_error="error",str(exc),exc.code
        except RuntimeError as exc:
            status,note = "error", str(exc)
        with self.transaction() as db:
            stopped=stop_signal.is_set(db) if mode in ("dynamic","cycle") or model!="simulator" else stop_signal.is_set()
            if stopped:
                status,note,measured="stopped","Остановлено оператором.",None
            if cooldown:
                # Ограничиваем только представимое значение даты, сохраняя длительные запреты.
                until = self.clock()+timedelta(seconds=min(cooldown,200000000000))
                db.execute("""INSERT INTO cooldowns VALUES(?,?) ON CONFLICT(provider)
                    DO UPDATE SET until_at=max(until_at,excluded.until_at)""",(model,until.isoformat()))
                if http_status in (429,503):
                    router.defer_provider(db,router.group(config,model),until)
                    if (mode=="dynamic" or config.get("managed")) and admission.credential_scope(config):
                        router.defer_provider(db,admission.credential_scope(config),until)
                    if (http_status==429 or mode=="dynamic" or config.get("managed")) and config.get("endpoint_group"):
                        router.defer_provider(db,config["endpoint_group"],until)
            if design_row:
                selfdev.save_candidate(db,self,design_row,candidate if status=="passed" else None,key,role,note)
            if status=="passed" and candidate is not None and not design_row:
                factory.manage(db,self,"tool_draft",{"need":need,"code":candidate})
            if status == "passed" and mode == "practice":
                engine.propose(db,key,role,module,level,source,label,method.strip(),"Успешная практика")
            if status == "passed" and mode == "exam":
                db.execute("UPDATE skills SET verified_run=coalesce(verified_run,?) WHERE id=?",(key,skill["id"]))
            db.execute("UPDATE runs SET status=?,answer=?,note=?,finished=?,units=?,metering=? WHERE id=?",
                       (status,json.dumps(answer,ensure_ascii=False),note,self.clock().isoformat(),
                        units if usage is None else usage,"simulated" if model=="simulator" else ("reserve" if usage is None else "reported"),key))
            db.execute("UPDATE runs SET metrics=?,cost_micro=?,http_status=? WHERE id=?",(json.dumps(measured) if measured else None,spending.settle(config,cost,usage),http_status,key))
            failure=engine.issue(expected,answer) if status=="failed" else None
            if status=="failed" and failure is None:
                failure="method"
            db.execute("UPDATE runs SET issue=? WHERE id=?",(failure,key))
            if config.get("managed"):
                api_manager.outcome(db,self,config,key,status,http_status,protocol_error,time.monotonic()-began)
            if team_plan:
                teams.model_outcome(db,self,team[0],team[1],key)
            completed=db.execute("SELECT * FROM runs WHERE id=?",(key,)).fetchone()
            if cycle_plan:
                control_center.finish(db,self,session,unit,attempt,completed)
            status=completed["status"]
            if status=="failed" and mode=="practice":
                engine.repeated_error(db,completed)
            engine.record_example(db,completed)
            observations(db,key,role,mode,status,self.clock())
            record_event(db,self.clock(),status,f"{role} · {mode} · {key}")
        return {"id":key,"status":status}
