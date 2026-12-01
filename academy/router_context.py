"""Context selection for routed tasks. Stable lexical scoring and exact byte budgets."""
import json

from .curriculum import LESSONS, assignment, solve
from . import factory

from .memory_search import LEXICAL as RELEVANCE_POLICY,search,words


def select(db,task,data,expanded=False):
    role,module,project=(task[k] for k in ("role","module","project"))
    query=words(" ".join((task["goal"],LESSONS[role][1],assignment(role,data))))
    selected=memory(db,role,project,query,task["context_bytes"] if expanded else task["context_bytes"]//2,
                    8 if expanded else 3)
    budget=task["context_bytes"] if expanded else task["context_bytes"]//2
    skill=db.execute("""SELECT s.* FROM skills s JOIN runs r ON r.id=s.created_run
        WHERE s.role=? AND s.module=? AND active=1 AND s.verified_run IS NOT NULL AND r.level<=?""",
        (role,module,task["level"])).fetchone()
    # Instruction and memories share the auxiliary context allocation.
    if skill:
        while selected and len(json.dumps(selected,ensure_ascii=False).encode())+len(skill["method"].encode())>budget:
            selected.pop()
        if len(skill["method"].encode())+2>budget:
            skill=None
    tool=None
    if module=="revision":
        found=db.execute("SELECT id FROM tool_versions WHERE active=1 AND approved IS NOT NULL").fetchone()
        if found:
            tool=factory.get(db,found[0],approved=True)
    return selected,skill,tool


def memory(db,role,project,query,budget,limit,*,usage_tiebreak=False):
    return search(db,role,project,policy=RELEVANCE_POLICY,query=query,budget=budget,limit=limit,
                  usage_tiebreak=usage_tiebreak)


def parts(data,strategy):
    if strategy!="decompose":
        return [data]
    rows=data["records"]
    middle=len(rows)//2
    return [dict(data,records=rows[:middle]),dict(data,records=rows[middle:])]
