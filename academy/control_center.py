"""Resumable, operator-driven curriculum on the existing Academy run ledger."""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from uuid import uuid4

from . import api_manager, engine, factory, modules, providers, router, spending, trials
from .curriculum import LESSONS, exercise, solve
from .learning import comparison, record_event
from .management import Problem, string

NETWORK = {"baseline": "student", "teach": "teacher", "practice": "student",
           "exam": "student", "qualify": "student", "blind": "examiner", "transfer": "student"}
PHASES = ("baseline", "teach", "practice", "exam", "qualify", "blind", "approve", "transfer")
TERMINAL = ("done", "stopped", "expired", "failed", "unknown")
DIRECTIONS = {"documents": ("clerk", "quality", "researcher", "planner"),
              "engineering": ("developer", "architect", "engineer", "quality"),
              "knowledge": ("keeper", "teacher", "examiner", "researcher"),
              "assurance": ("security", "quality", "examiner", "planner")}
CASE_ID = re.compile(r"\b[KR]-[0-9a-f]{16}-", re.I)


def migrate(db):
    db.execute("""CREATE TABLE academy_sessions (
        id TEXT PRIMARY KEY, family TEXT NOT NULL, version INTEGER NOT NULL,
        previous TEXT REFERENCES academy_sessions(id), project TEXT NOT NULL, goal TEXT NOT NULL,
        direction TEXT NOT NULL, spec TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL,
        deadline TEXT, UNIQUE(family,version))""")
    db.execute("""CREATE TABLE academy_units (
        session TEXT REFERENCES academy_sessions(id) NOT NULL, position INTEGER NOT NULL,
        role TEXT NOT NULL, module TEXT NOT NULL, level INTEGER NOT NULL, phase INTEGER NOT NULL DEFAULT 0,
        method TEXT, skill INTEGER REFERENCES skills(id), tool INTEGER REFERENCES tool_versions(id),
        PRIMARY KEY(session,position))""")
    db.execute("""CREATE TABLE academy_attempts (
        id TEXT PRIMARY KEY, session TEXT NOT NULL, position INTEGER NOT NULL, stage TEXT NOT NULL,
        model TEXT NOT NULL, created TEXT NOT NULL, state TEXT NOT NULL, spec TEXT NOT NULL,
        run TEXT REFERENCES runs(id), FOREIGN KEY(session,position) REFERENCES academy_units(session,position))""")
    db.execute("CREATE INDEX academy_attempt_queue ON academy_attempts(session,position,state)")
    db.execute("CREATE TABLE project_caps (project TEXT PRIMARY KEY, monthly_micro INTEGER NOT NULL)")
    db.execute("CREATE TABLE network_gate (id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL)")
    db.execute("INSERT INTO network_gate VALUES (1,0)")
    db.execute("PRAGMA user_version=13")


def get(db, key):
    row = db.execute("SELECT * FROM academy_sessions WHERE id=?", (router.key(key),)).fetchone()
    if not row:
        raise Problem("Учебная сессия не найдена.", 404)
    return row


def active_unit(db, key):
    return db.execute("""SELECT * FROM academy_units WHERE session=? AND phase<?
        ORDER BY position LIMIT 1""", (key, len(PHASES))).fetchone()


def gate(db):
    return bool(db.execute("SELECT paused FROM network_gate").fetchone()[0])


def network(academy, req):
    if type(req.get("paused")) is not bool:
        raise Problem("Подтвердите остановку или возобновление внешних вызовов.")
    with academy.transaction() as db:
        db.execute("UPDATE network_gate SET paused=?", (int(req["paused"]),))
        if req["paused"]:
            academy.network_cancel.set()
        elif academy.network_cancel.is_set():
            # Active workers retain their original, permanently cancelled signal.
            academy.network_cancel = type(academy.network_cancel)()
        record_event(db, academy.clock(), "network_gate", "Внешние вызовы остановлены." if req["paused"] else "Ручной допуск возобновлён.")
    return {"paused": req["paused"]}


class ExternalStop:
    with_db = True

    def __init__(self, parent, signal):
        self.parent, self.signal = parent, signal

    def is_set(self, db=None):
        return self.signal.is_set() or (self.parent.is_set(db) if hasattr(self.parent, "task") else self.parent.is_set())


class Stop:
    with_db = True
    def __init__(self, academy, session, parent):
        self.academy, self.session, self.parent = academy, session, parent

    def is_set(self, db=None):
        if self.parent.is_set(db) if hasattr(self.parent, "with_db") else self.parent.is_set():
            return True
        if db is None:
            with closing(self.academy.connect()) as conn:
                return self.is_set(conn)
        return db.execute("SELECT state FROM academy_sessions WHERE id=?", (self.session,)).fetchone()[0] != "active"


def plan(academy, req):
    if req.get("automation", "manual") != "manual":
        raise Problem("Учебные вызовы требуют подтверждения каждого запроса.", 403)
    direction = req.get("direction", "documents")
    if not isinstance(direction, str) or direction not in DIRECTIONS:
        raise Problem("Выберите направление подготовки.")
    roles = req.get("roles") or list(DIRECTIONS[direction])
    models = req.get("models", [])
    if (not isinstance(roles, list) or not 1 <= len(roles) <= len(LESSONS)
            or any(not isinstance(r, str) or r not in LESSONS for r in roles) or len(set(roles)) != len(roles)):
        raise Problem("Выберите уникальных специалистов из каталога.")
    if not isinstance(models, list) or len(models) > 40 or any(not isinstance(m, str) or m not in academy.models for m in models):
        raise Problem("Проверьте выбранные модели.")
    spec = {name: router.limit(req, name, default, low, high) for name, default, low, high in [
        ("level", 1, 1, 3), ("max_calls", 7 * len(roles), 1, 100),
        ("max_tokens", 160000, 1, 100000000), ("max_micro", 0, 0, 10**11),
        ("max_seconds", 7200, 60, 7 * 86400), ("max_failures", 2, 0, 20),
        ("max_iterations", 3, 1, 10), ("max_parallel", 1, 1, 1)]}
    for flag in ("research", "synthetic", "use_tool"):
        spec[flag] = req.get(flag, False)
        if type(spec[flag]) is not bool:
            raise Problem("Требуется явное разрешение.")
    spec.update(models=sorted(set(models)), automation="manual")
    project = string(req.get("project", "AI Academy"), 100)
    goal = string(req.get("goal"), 600)
    key = str(uuid4())
    now = academy.clock().isoformat()
    with academy.transaction() as db:
        previous = get(db, req["previous"]) if req.get("previous") is not None else None
        family = previous["family"] if previous else key
        if previous and previous["state"] not in ("draft", *TERMINAL):
            raise Problem("Закройте предыдущую сессию перед новой версией.", 409)
        version = db.execute("SELECT coalesce(max(version),0)+1 FROM academy_sessions WHERE family=?", (family,)).fetchone()[0]
        db.execute("INSERT INTO academy_sessions VALUES(?,?,?,?,?,?,?,?,?,?,NULL)",
                   (key, family, version, previous["id"] if previous else None, project, goal,
                    direction, json.dumps(spec), "draft", now))
        for pos, role in enumerate(roles):
            available = modules.catalog(role)
            selected = "revision" if direction == "documents" and role == "clerk" else "file" if "file" in available else "base"
            if not (direction == "documents" and role == "clerk"):
                recent = db.execute("""SELECT module FROM runs WHERE project=? AND role=? AND level=?
                    AND mode IN ('diagnostic','exam','practice') AND status IN ('failed','passed')
                    AND json_extract(environment,'$.evidence')='model' ORDER BY rowid DESC LIMIT 1""",
                    (project, role, spec["level"])).fetchone()
                if recent and recent["module"] in available:
                    selected = recent["module"]
            db.execute("INSERT INTO academy_units(session,position,role,module,level) VALUES(?,?,?,?,?)",
                       (key, pos, role, selected, spec["level"]))
        record_event(db, academy.clock(), "academy_plan", key)
    return view(academy, key)


def project_cap(academy, req):
    project = string(req.get("project"), 100)
    amount = router.limit(req, "monthly_micro", 0, 0, 10**12)
    with academy.transaction() as db:
        db.execute("""INSERT INTO project_caps VALUES (?,?) ON CONFLICT(project)
            DO UPDATE SET monthly_micro=excluded.monthly_micro""", (project, amount))
        record_event(db, academy.clock(), "project_cap", project)
    return {"project": project, "monthly_micro": amount}


def tally(db, key):
    row = db.execute("""SELECT count(*) calls, coalesce(sum(r.units),0) tokens, coalesce(sum(r.cost_micro),0) cost,
        coalesce(sum(a.state='failed'),0) failures,
        coalesce(sum(a.state IN ('running','unknown') OR (a.run IS NOT NULL AND r.metering='reserve')),0) uncertain
        FROM academy_attempts a JOIN runs r ON r.id=a.run WHERE a.session=?""", (key,)).fetchone()
    return dict(row)


def guard(db, academy, session, unit, units=0, cost=0, stage=None):
    if session["state"] != "active":
        raise Problem("Сессия должна быть активна.", 409)
    seconds = (datetime.fromisoformat(session["deadline"]) - academy.clock()).total_seconds()
    if seconds <= 0:
        raise Problem("Срок учебной сессии истёк.", 409)
    spec = json.loads(session["spec"])
    used = tally(db, session["id"])
    if stage is not None:
        attempts = db.execute("""SELECT count(*) FROM academy_attempts
            WHERE session=? AND position=? AND stage=? AND run IS NOT NULL""",
            (session["id"], unit["position"], stage)).fetchone()[0]
        if (used["calls"] >= spec["max_calls"] or used["tokens"] + units > spec["max_tokens"]
                or used["cost"] + cost > spec["max_micro"] or attempts >= spec["max_iterations"]
                or used["failures"] > spec["max_failures"]):
            raise Problem("Достигнут предел учебной сессии.", 409)
    return seconds


def attempt_for(db, unit, stage):
    return db.execute("""SELECT a.model,a.spec,r.* FROM academy_attempts a JOIN runs r ON r.id=a.run
        WHERE a.session=? AND a.position=? AND stage=? AND a.state='done' ORDER BY a.rowid DESC LIMIT 1""",
        (unit["session"], unit["position"], stage)).fetchone()


def select(db, academy, session, unit, stage):
    spec = json.loads(session["spec"])
    baseline = attempt_for(db, unit, "baseline")
    teacher = attempt_for(db, unit, "teach")
    pairs = (baseline, teacher) if stage == "blind" else (baseline,) if stage == "transfer" else ()
    reasons = []
    eligible = []
    now = academy.clock()
    day = now.astimezone(academy.zone)
    external_paused = gate(db)
    for name in spec["models"] or sorted(academy.models):
        if name not in academy.models:
            continue
        model, config = academy.models[name], academy.config.get(name, {})
        reason = None
        environment = trials.environment(academy, name)
        kind = model["evidence"]
        if not spec["synthetic"] and kind != "model" or spec["synthetic"] and name == "simulator" and not spec["models"]:
            reason = "evidence_kind"
        elif not model["enabled"] or NETWORK[stage] not in model["model_roles"]:
            reason = "role_or_disabled"
        elif name != "simulator" and ("academy" not in config["scenarios"] or not config.get("context")):
            reason = "scenario_or_unknown_context"
        elif config.get("managed") and not api_manager.usable(db, name, config):
            reason = "provider_paused"
        elif name != "simulator" and (external_paused or router.pause_at(db, config, name, now) or
                                      not config["hours"][0] <= day.hour < config["hours"][1]):
            reason = "provider_window"
        elif pairs and any(p and (p["source"] == environment["source"] or
                                    json.loads(p["environment"])["model"] == environment["model"]) for p in pairs):
            reason = "independent_source_required"
        elif stage in ("practice", "exam", "qualify") and (not baseline or name != baseline["model"] or
                   any(json.loads(baseline["environment"]).get(k) != v for k,v in environment.items())):
            reason = "paired_environment_required"
        if not reason:
            evidence = router.evidence(db, academy, dict(unit, project=session["project"]), name)
            if stage not in ("practice", "exam", "qualify"):
                if evidence["level"] == "observed_below_threshold":
                    reason = "below_threshold"
                elif not spec["research"] and evidence["level"] != "confirmed":
                    reason = "diagnostic_required"
        if reason:
            reasons.append({"model": name, "reason": reason})
        else:
            cost_rank = config.get("cost_rank", 10001)
            rate = config.get("input_usd_micro_per_million", float("inf")) + config.get("output_usd_micro_per_million", 0)
            prefer_different = int(stage == "teach" and baseline is not None and name == baseline["model"])
            eligible.append(((prefer_different, evidence["level"] != "confirmed", cost_rank, rate,
                              evidence["seconds"] or float("inf"), name), name, evidence))
    eligible.sort()
    return eligible, reasons


def material(db, academy, session, unit, stage, attempt):
    model = attempt["model"]
    config = academy.config.get(model, {})
    case = attempt["case"]
    method = unit["method"] if stage in ("practice", "exam", "qualify") else None
    if stage == "transfer":
        version = db.execute("SELECT method FROM skills WHERE id=? AND verified_run IS NOT NULL", (unit["skill"],)).fetchone()
        if not version:
            raise Problem("Нужна утверждённая версия методики.", 409)
        method = version["method"]
    tool = None
    if stage == "transfer" and unit["tool"]:
        tool = factory.get(db, unit["tool"], approved=True)
        case = dict(case, tool_observations=factory.observations(tool, case, academy.cancel))
    before = attempt_for(db, unit, "baseline")
    correction = engine.REMEDY.get(before["issue"]) if stage == "teach" and before else None
    history = ()
    if stage == "teach" and not json.loads(session["spec"])["synthetic"]:
        # Previously approved curriculum methods only. Ordinary project documents and free text stay local.
        history = [dict(r) for r in db.execute("""SELECT m.id,m.body FROM memory m JOIN runs r ON r.id=m.origin
            WHERE m.status='verified' AND m.scope='project' AND m.owner=? AND m.category='method'
            AND r.mode='cycle' AND r.role=? AND r.module=? ORDER BY m.id DESC LIMIT 2""",
            (session["project"], unit["role"], unit["module"]))]
    messages = providers.messages(unit["role"], case, method, history, correction, None, NETWORK[stage])
    env = trials.environment(academy, model)
    if json.loads(session["spec"])["synthetic"]:
        env.update(evaluation_kind="fixture")
    else:
        env.update(evaluation_kind="model")
    output = min(academy.output, config.get("output", academy.output))
    wire = providers.request_payload(config, messages, output)[1] if model != "simulator" else messages
    snapshot = {"environment": env, "provider_rev": config.get("provider_rev"), "memory": [m["id"] for m in history],
                "wire_hash": sha256(wire).hexdigest() if isinstance(wire, bytes) else engine.digest(wire), "skill": unit["skill"] if method else None,
                "tool": tool["id"] if tool else None}
    units = 0 if model == "simulator" else len(json.dumps(messages, ensure_ascii=False).encode()) + 128 + output
    cost = spending.quote(config, max(0, units - output), output)
    return case, messages, snapshot, units, cost


def prepare(academy, req):
    with academy.transaction() as db:
        session = get(db, req.get("id"))
        unit = active_unit(db, session["id"])
        if unit is None or PHASES[unit["phase"]] not in NETWORK:
            raise Problem("На очереди локальное утверждение или программа завершена.", 409)
        stage = PHASES[unit["phase"]]
        guard(db, academy, session, unit, stage=stage)
        if db.execute("SELECT 1 FROM academy_attempts WHERE session=? AND state='running'", (session["id"],)).fetchone():
            raise Problem("Дождитесь окончания вызова.", 409)
        if stage == "exam":
            previous = attempt_for(db, unit, "baseline")
            case = json.loads(previous["spec"])["case"]
        else:
            closed = stage not in ("teach", "practice")
            case = exercise(unit["role"], closed, level=unit["level"], holdout=closed, module=unit["module"])
            before = attempt_for(db, unit, "baseline")
            if stage in ("teach", "practice") and before and before["issue"] in engine.REMEDY:
                case = engine.remedial(unit["role"], unit["module"], unit["level"], before["issue"], case)
        eligible, reasons = select(db, academy, session, unit, stage)
        for _, model, observed in eligible:
            packet = {"model": model, "case": case, "decision": {"evidence":observed, "excluded":reasons[:40],
                      "base_lineage":"unverified", "role":NETWORK[stage]}}
            _, _, snapshot, units, cost = material(db, academy, session, unit, stage, packet)
            if model != "simulator" and units > academy.config[model]["context"]:
                reasons.append({"model":model, "reason":"context_limit"})
                continue
            guard(db, academy, session, unit, units, cost, stage)
            packet.update(snapshot=snapshot, tokens=units, cost=cost)
            break
        else:
            raise Problem("Нет допустимой модели для этапа. Проверьте диагностику, доступность, контекст и раздельность источников.", 409)
        db.execute("DELETE FROM academy_attempts WHERE session=? AND state IN ('cancelled','awaiting') AND run IS NULL", (session["id"],))
        key = str(uuid4())
        db.execute("INSERT INTO academy_attempts VALUES(?,?,?,?,?,?,?, ?,NULL)",
                   (key, session["id"], unit["position"], stage, model, academy.clock().isoformat(),
                    "awaiting", json.dumps(packet, ensure_ascii=False)))
    return view(academy, session["id"])


def authorize(db, academy, key, model):
    row = db.execute("SELECT * FROM academy_attempts WHERE id=?", (key,)).fetchone()
    if not row or row["state"] != "awaiting" or row["model"] != model:
        raise Problem("Подготовьте новый запрос для текущего этапа.", 409)
    session = get(db, row["session"])
    unit = active_unit(db, row["session"])
    if not unit or unit["position"] != row["position"] or PHASES[unit["phase"]] != row["stage"]:
        raise Problem("План изменился. Подготовьте новый запрос.", 409)
    packet = json.loads(row["spec"])
    case, messages, snapshot, _, _ = material(db, academy, session, unit, row["stage"], packet)
    if snapshot != packet["snapshot"]:
        raise Problem("Профиль или содержимое запроса изменились. Подготовьте новый запрос.", 409)
    return session, unit, row, case, messages, snapshot


def send(academy, req):
    if req.get("confirmed") is not True:
        raise Problem("Подтвердите отдельную отправку подготовленного запроса.", 403)
    key = router.key(req.get("attempt"))
    with closing(academy.connect()) as db:
        row = db.execute("""SELECT a.*,u.role,u.module,u.level,s.project FROM academy_attempts a
            JOIN academy_units u ON u.session=a.session AND u.position=a.position
            JOIN academy_sessions s ON s.id=a.session WHERE a.id=?""", (key,)).fetchone()
        if not row or row["session"] != req.get("id"):
            raise Problem("Запрос не найден в этой сессии.", 404)
        parameters = dict(id=key, model=row["model"], role=row["role"], module=row["module"],
                          level=row["level"], mode="cycle", project=row["project"], job_role=NETWORK[row["stage"]])
    academy.run(parameters, cycle=key)
    return view(academy, row["session"])


def record(db, row, key):
    db.execute("UPDATE academy_attempts SET state='running',run=? WHERE id=?", (key, row["id"]))


def valid_method(answer):
    method = answer.get("method") if isinstance(answer, dict) else None
    if isinstance(method, str) and 1 <= len(method.strip()) <= 800 and not CASE_ID.search(method):
        return method.strip()
    return None


def finish(db, academy, session, unit, attempt, run):
    stage, result = attempt["stage"], run["status"]
    api = db.execute("SELECT outcome FROM api_usage WHERE run=?", (run["id"],)).fetchone()
    unknowable = (run["model"] != "simulator" and run["http_status"] in (None, 504) and result in ("error", "interrupted", "stopped")
                  or api and api["outcome"] in ("unknown_outcome", "stopped_unknown", "response_model_mismatch"))
    if unknowable:
        state = "unknown"
    elif result == "error" and run["http_status"] in (401, 402, 403, 429, 503):
        state = "waiting_provider"
    elif result == "passed" or (result == "failed" and stage in ("baseline", "exam", "transfer")):
        state = "done"
    else:
        state = "failed"
    db.execute("UPDATE academy_attempts SET state=? WHERE id=?", (state, attempt["id"]))
    if state == "unknown":
        db.execute("UPDATE academy_sessions SET state='unknown' WHERE id=? AND state!='stopped'", (session["id"],))
        return
    if state != "done":
        stats = tally(db, session["id"])
        cap = json.loads(session["spec"])
        tries = db.execute("""SELECT count(*) FROM academy_attempts WHERE session=? AND position=? AND stage=?
            AND run IS NOT NULL""", (session["id"], unit["position"], stage)).fetchone()[0]
        if (stats["failures"] > cap["max_failures"] or stats["calls"] >= cap["max_calls"]
                or tries >= cap["max_iterations"]):
            db.execute("UPDATE academy_sessions SET state='failed' WHERE id=? AND state='active'", (session["id"],))
        return
    if stage == "teach":
        answer = json.loads(run["answer"])
        db.execute("UPDATE academy_units SET method=? WHERE session=? AND position=?",
                   (valid_method(answer), session["id"], unit["position"]))
    advance(db, session["id"], unit)


def advance(db, key, unit):
    db.execute("UPDATE academy_units SET phase=phase+1 WHERE session=? AND position=?", (key, unit["position"]))
    if active_unit(db, key) is None:
        db.execute("UPDATE academy_sessions SET state='done' WHERE id=? AND state='active'", (key,))


def approve(db, academy, session, unit, req):
    if not unit or PHASES[unit["phase"]] != "approve" or req.get("confirmed") is not True:
        raise Problem("Требуется отдельное утверждение проверенной методики.", 409)
    guard(db, academy, session, unit)
    teach = attempt_for(db, unit, "teach")
    exam = attempt_for(db, unit, "exam")
    qualify = attempt_for(db, unit, "qualify")
    blind = attempt_for(db, unit, "blind")
    if not teach or not exam or not qualify or not blind or not unit["method"]:
        raise Problem("Нужны завершённый экзамен и независимая проверка.", 409)
    spec = json.loads(session["spec"])
    if spec["use_tool"] and unit["module"] == "revision":
        if unit["tool"] is None:
            raise Problem("Подготовьте и проверьте инструмент в Skill Factory.", 409)
        tool = factory.get(db, unit["tool"])
        report = json.loads(tool["report"] or "{}")
        if not report or report["passed"] != report["total"]:
            raise Problem("Инструмент должен пройти независимую проверку.", 409)
        # A fixture may exercise the existing approved tool, but cannot activate a new global version.
        if not spec["synthetic"]:
            factory.manage(db, academy, "tool_approve", {"id": unit["tool"]})
        elif not tool["approved"]:
            raise Problem("Для тестовой сессии выберите уже утверждённый инструмент из отдельного контура.", 409)
    skill = engine.propose(db, teach["id"], unit["role"], unit["module"], unit["level"],
                           teach["source"], teach["label"], unit["method"], "Управляемая учебная сессия")
    db.execute("UPDATE skills SET verified_run=? WHERE id=?", (qualify["id"], skill))
    db.execute("UPDATE academy_units SET skill=? WHERE session=? AND position=?", (skill, session["id"], unit["position"]))
    if not spec["synthetic"]:
        db.execute("UPDATE skills SET active=0 WHERE role=? AND module=?", (unit["role"], unit["module"]))
        db.execute("UPDATE skills SET active=1 WHERE id=?", (skill,))
        if not db.execute("""SELECT 1 FROM memory WHERE scope='project' AND owner=? AND category='method'
                          AND body=? AND status!='rejected'""", (session["project"], unit["method"])).fetchone():
            db.execute("""INSERT INTO memory(family,version,scope,owner,category,body,origin,status,checked_by,created)
                       VALUES(?,1,'project',?,'method',?,?,'verified',?,?)""",
                       (str(uuid4()), session["project"], unit["method"], teach["id"], qualify["id"], academy.clock().isoformat()))
    advance(db, session["id"], unit)


def control(academy, req):
    action = req.get("action")
    with academy.transaction() as db:
        session = get(db, req.get("id"))
        key, state = session["id"], session["state"]
        unit = active_unit(db, key)
        if action == "start" and state == "draft":
            if req.get("confirmed") is not True:
                raise Problem("Утвердите план и ограничения.", 403)
            deadline = (academy.clock() + timedelta(seconds=json.loads(session["spec"])["max_seconds"])).isoformat()
            db.execute("UPDATE academy_sessions SET state='active',deadline=? WHERE id=?", (deadline, key))
        elif (action == "pause" and state == "active") or (action == "stop" and state not in ("done", "stopped", "expired")):
            db.execute("UPDATE academy_sessions SET state=? WHERE id=?", ("paused" if action=="pause" else "stopped", key))
            db.execute("UPDATE academy_attempts SET state='cancelled' WHERE session=? AND state='awaiting'", (key,))
        elif action == "resume" and state == "paused":
            if db.execute("SELECT 1 FROM academy_attempts WHERE session=? AND state='running'", (key,)).fetchone():
                raise Problem("Дождитесь остановки локального ожидания.", 409)
            new_state = "expired" if academy.clock() >= datetime.fromisoformat(session["deadline"]) else "active"
            db.execute("UPDATE academy_sessions SET state=? WHERE id=?", (new_state, key))
        elif action == "approve":
            approve(db, academy, session, unit, req)
        elif action == "tool" and state == "active" and unit and PHASES[unit["phase"]] == "approve":
            spec = json.loads(session["spec"])
            if not spec["use_tool"] or unit["module"] != "revision" or req.get("confirmed") is not True:
                raise Problem("Инструмент доступен после отдельного согласия для модуля приёмки изменений.", 409)
            guard(db, academy, session, unit)
            if db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone():
                raise Problem("Дождитесь активного занятия перед проверкой Skill Factory.", 409)
            active = db.execute("SELECT id FROM tool_versions WHERE active=1").fetchone()
            version = unit["tool"] or (active[0] if active else None)
            if not version and spec["synthetic"]:
                raise Problem("Утвердите шаблон в Skill Factory выделенной тестовой установки.", 409)
            if not version:
                version = factory.manage(db, academy, "tool_draft", {"need": "Учебная сессия " + key + " · сравнение редакций"})
            factory.manage(db, academy, "tool_check", {"id": version})
            db.execute("UPDATE academy_units SET tool=? WHERE session=? AND position=?", (version, key, unit["position"]))
        else:
            raise Problem("Действие недоступно в текущем состоянии.", 409)
        record_event(db, academy.clock(), "academy_" + action, key)
    return view(academy, key)


def recover(db):
    db.execute("UPDATE academy_attempts SET state='cancelled' WHERE state='awaiting'")
    db.execute("""UPDATE academy_sessions SET state='unknown' WHERE state!='stopped' AND id IN (
        SELECT a.session FROM academy_attempts a JOIN runs r ON r.id=a.run WHERE a.state='running' AND r.model!='simulator')""")
    db.execute("""UPDATE academy_attempts SET state=CASE WHEN (SELECT model FROM runs WHERE id=run)='simulator'
        THEN 'failed' ELSE 'unknown' END WHERE state='running'""")


def historical_status(academy, rows):
    exams = [r for r in rows if r["stage"] in ("qualify", "transfer") and r["status"] in ("passed", "failed")]
    if not exams:
        return "declared"
    later = exams[-1]
    if any(r["status"] == "passed" for r in exams[:-1]) and later["status"] == "failed":
        return "lost"
    if later["model"] not in academy.models or not academy.models[later["model"]]["enabled"] or json.loads(later["environment"]).get("revision") != academy.models[later["model"]]["revision"]:
        return "stale"
    if any(r["stage"]=="qualify" and r["status"]=="passed" for r in exams) and later["stage"]=="transfer" and later["status"]=="passed":
        return "confirmed"
    return "preliminary"


def view(academy, key=None):
    with closing(academy.connect()) as db:
        if key is None:
            items = [dict(r) for r in db.execute("""SELECT id,family,version,project,direction,goal,state,created,deadline
                FROM academy_sessions ORDER BY rowid DESC LIMIT 100""")]
            return {"sessions": items, "network_paused": gate(db), "directions": DIRECTIONS}
        session = dict(get(db, key))
        session["spec"] = json.loads(session["spec"])
        units = []
        completed = 0
        for unit in db.execute("SELECT * FROM academy_units WHERE session=? ORDER BY position", (key,)):
            item = {k: unit[k] for k in ("position", "role", "module", "level", "skill", "tool")}
            item["phase"] = PHASES[unit["phase"]] if unit["phase"] < len(PHASES) else "done"
            item["method"] = unit["method"] if unit["phase"] >= PHASES.index("approve") else None
            completed += unit["phase"]
            rows = db.execute("""SELECT a.id,a.model,a.stage,a.state,a.spec,r.status,r.metrics,r.environment,
                r.finished,r.units,r.cost_micro,r.issue,r.metering,r.skill_id,r.tool_version
                FROM academy_attempts a LEFT JOIN runs r ON r.id=a.run
                WHERE a.session=? AND a.position=? AND a.state!='cancelled' ORDER BY a.rowid""",
                (key, item["position"])).fetchall()
            stages = []
            for row in rows:
                packet = json.loads(row["spec"])
                shown = dict(row)
                shown.pop("spec")
                shown["metrics"] = json.loads(row["metrics"]) if row["metrics"] else None
                shown["environment"] = json.loads(row["environment"] or "null")
                shown.update({k: packet[k] for k in ("tokens", "cost", "decision")})
                shown["wire_hash"] = packet["snapshot"]["wire_hash"]
                stages.append(shown)
            item["attempts"] = stages
            item["competence"] = historical_status(academy, rows)
            before = next((r["metrics"] for r in stages if r["stage"]=="baseline" and r["state"]=="done"), None)
            after = next((r["metrics"] for r in reversed(stages) if r["stage"]=="exam" and r["metrics"]), None)
            item["comparison"] = comparison(before, after)
            issue = next((r["issue"] for r in reversed(stages) if r["issue"]), None)
            item["recommendation"] = engine.REMEDY.get(issue)
            units.append(item)
        counts = tally(db, key)
        cap = db.execute("SELECT monthly_micro FROM project_caps WHERE project=?", (session["project"],)).fetchone()
        if session["state"] in ("active", "paused") and academy.clock() >= datetime.fromisoformat(session["deadline"]):
            session["state"] = "expired"
        return dict(session, units=units, usage=counts, progressed=completed,
                    total=len(units) * len(PHASES), project_monthly_micro=cap[0] if cap else None,
                    network_paused=gate(db))


def agent_report(academy, role):
    if role not in LESSONS:
        raise Problem("Неизвестная профессиональная роль.", 404)
    with closing(academy.connect()) as db:
        history = db.execute("""SELECT a.stage,a.state,a.session,r.module,r.level,r.model,r.source,r.status,r.issue,
            r.finished,r.metrics,r.environment,r.skill_id,r.tool_version
            FROM academy_attempts a JOIN runs r ON r.id=a.run
            WHERE r.role=? AND a.stage IN ('qualify','transfer') AND r.status IN ('passed','failed')
            ORDER BY r.rowid DESC LIMIT 200""", (role,)).fetchall()
        groups = {}
        for run in reversed(history):
            env = json.loads(run["environment"])
            kind = env["evaluation_kind"]
            groups.setdefault((run["module"],run["level"],kind), []).append(run)
        cells = []
        for (module, level, kind), runs in groups.items():
            current = historical_status(academy, runs)
            sessions = {r["session"] for r in runs if r["status"]=="passed" and r["stage"]=="qualify"}
            if current == "confirmed" and runs[-1]["session"] not in sessions:
                current = "preliminary"
            results = [{**{k:r[k] for k in ("stage","model","status","issue","finished","skill_id","tool_version","session")},
                        "revision":json.loads(r["environment"])["revision"],
                        "metrics":json.loads(r["metrics"] or "null")} for r in reversed(runs)]
            cells.append({"module":module,"level":level,"kind":kind,"state":current,"independent":len(results),
                          "passed":sum(r["status"]=="passed" for r in runs),"results":results[:25],
                          "recommendation":engine.REMEDY.get(runs[-1]["issue"])})
        return {"role":role,"cells":cells}
