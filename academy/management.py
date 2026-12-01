"""Операции оператора используют те же транзакции, что и учебные занятия."""
import uuid
import re
from .curriculum import LESSONS
from .learning import record_event


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def string(value, limit):
    if not isinstance(value,str) or not 0<len(value.strip())<=limit:
        raise Problem(f"Ожидается текст длиной от 1 до {limit}.")
    return value.strip()


def manage(academy, action, req):
    if any(req.get(k) is not None and type(req[k]) is not int for k in ("id","previous")):
        raise Problem("Ожидался числовой идентификатор записи.")
    from . import engine, trials, modules, factory, source_review
    clock = academy.clock()
    with academy.transaction() as db:
        result_id=None
        if action in ("tool_draft","tool_check","tool_approve"):
            if action=="tool_check" and db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone():
                raise Problem("Дождитесь окончания занятия.",409)
            result_id=factory.manage(db,academy,action,req)
            detail="Skill Factory · "+str(result_id)
        elif action=="source_propose":
            result_id=source_review.propose(db,academy,req)
            detail="Предложение по исходному коду #"+str(result_id)
        elif action=="series":
            result_id=trials.create(db,academy,req)
            detail="Создана закрытая серия "+result_id
        elif action=="series_freeze":
            trials.freeze(db,string(req.get("series"),64))
            detail="Зафиксированы версии навыка и памяти после обучения."
        elif action=="license":
            engine.license_example(db,req,clock.isoformat())
            detail="Изменены права на пример "+req["run"]
        elif action in ("pause","resume"):
            if action=="resume" and (db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone()
                                  or db.execute("SELECT 1 FROM selfdev_jobs WHERE stage='checking'").fetchone()):
                raise Problem("Дождитесь остановки активного вызова.",409)
            db.execute("UPDATE switches SET paused=?",(int(action=="pause"),))
            if action=="pause":
                academy.cancel.set()
            else:
                academy.cancel.clear()
            detail = "Все учебные запуски остановлены." if action=="pause" else "Ручные запуски разрешены."
        elif action=="program":
            role, level = req.get("role"),req.get("level")
            if not isinstance(role,str) or role not in LESSONS or type(level) is not int or level not in (1,2,3):
                raise Problem("Проверьте программу и уровень.")
            goal = string(req.get("goal"),240)
            module=req.get("module","base")
            if not isinstance(module,str) or module not in modules.catalog(role):
                raise Problem("Модуль отсутствует в программе.")
            db.execute("INSERT INTO programs(role,goal,level,module) VALUES(?,?,?,?) ON CONFLICT(role) DO UPDATE SET goal=excluded.goal,level=excluded.level,module=excluded.module",(role,goal,level,module))
            detail = f"{LESSONS[role][0]} · уровень {level} · {goal}"
        elif action=="revise_skill":
            current = db.execute("SELECT * FROM skills WHERE id=?",(req.get("id"),)).fetchone()
            if not current:
                raise Problem("Навык не найден.",404)
            method = string(req.get("method"),800)
            level=db.execute("SELECT level FROM runs WHERE id=?",(current["created_run"],)).fetchone()[0]
            result_id=engine.propose(db,current["created_run"],current["role"],current["module"],level,current["source"],
                                     current["label"],method,"Редакция оператора")
            db.execute("UPDATE skills SET parent_id=? WHERE id=?",(current["id"],result_id))
            detail = f"Черновик #{result_id} на основе навыка #{current['id']}."
        elif action=="activate":
            skill = db.execute('''SELECT s.* FROM skills s JOIN runs r ON r.id=s.created_run WHERE s.id=?
                AND coalesce(json_extract(r.environment,'$.evaluation_kind'),'model')!='fixture' ''',(req.get("id"),)).fetchone()
            if not skill or not skill["verified_run"]:
                raise Problem("Для утверждения нужен успешный независимый экзамен.",409)
            if skill["active"]:
                return {"ok":True}
            db.execute("UPDATE skills SET active=0 WHERE role=? AND module=? AND active=1",(skill["role"],skill["module"]))
            db.execute("UPDATE skills SET active=1 WHERE id=?",(skill["id"],))
            detail = f"{LESSONS[skill['role']][0]} · навык #{skill['id']} v{skill['version']} · {skill['label']}"
        elif action=="memory":
            category = req.get("category")
            scope = req.get("scope")
            if category not in ("knowledge","method","error","instruction","experiment","model","tool","strategy","template","program_skill") or scope not in ("individual","collective","project"):
                raise Problem("Проверьте тип и область памяти.")
            owner = "" if scope=="collective" else string(req.get("owner"),100)
            if scope=="individual" and owner not in LESSONS:
                raise Problem("Неизвестный специалист.")
            family, version = str(uuid.uuid4()),1
            if req.get("previous"):
                prior = db.execute("SELECT * FROM memory WHERE id=?",(req["previous"],)).fetchone()
                if not prior or (prior["scope"],prior["owner"],prior["category"])!=(scope,owner,category):
                    raise Problem("Область новой версии должна совпадать с исходной.")
                family, version = prior["family"],prior["version"]+1
                if db.execute("SELECT 1 FROM memory WHERE family=? AND version>=?",(family,version)).fetchone():
                    raise Problem("Уже существует следующая версия.",409)
            body,origin = string(req.get("body"),800),string(req.get("origin"),240)
            claim=string(req["claim_key"],120) if req.get("claim_key") else None
            if req.get("previous"): claim=prior["claim_key"]
            if db.execute("SELECT 1 FROM runs WHERE id=? AND mode!='practice'",(origin,)).fetchone() or "K-" in body and re.search(r"\bK-[0-9a-f]{16}-",body):
                raise Problem("Материал закрытого задания нельзя записать в учебную память.",409)
            if db.execute("SELECT 1 FROM memory WHERE scope=? AND owner=? AND category=? AND trim(body)=? AND status!='rejected'",(scope,owner,category,body)).fetchone():
                raise Problem("Такая запись уже существует.",409)
            if claim and not req.get("previous") and db.execute("SELECT 1 FROM memory WHERE scope=? AND owner=? AND claim_key=? AND status!='rejected'",(scope,owner,claim)).fetchone():
                raise Problem("Для изменения этого утверждения создайте новую версию.",409)
            result=db.execute("""INSERT INTO memory(family,version,scope,owner,category,body,origin,status,created)
                VALUES(?,?,?,?,?,?,?,'pending',?)""",(family,version,scope,owner,category,body,origin,clock.isoformat()))
            db.execute("UPDATE memory SET claim_key=? WHERE id=?",(claim,result.lastrowid))
            detail = f"Предложена запись #{result.lastrowid}, v{version}."
        elif action=="review":
            verdict = req.get("verdict")
            if verdict not in ("verified","rejected"):
                raise Problem("Проверьте решение рецензента.")
            evidence=string(req.get("evidence"),240)
            changed=db.execute("UPDATE memory SET status=?,checked_by=? WHERE id=? AND status='pending'",(verdict,"Оператор: "+evidence,req.get("id")))
            if not changed.rowcount:
                raise Problem("Запись уже проверена или отсутствует.",409)
            detail = f"Память #{req.get('id')} · {verdict} · {evidence}"
        else:
            raise Problem("Неизвестная операция.",404)
        record_event(db,clock,action,detail)
    return {"ok":True,"result":result_id}
