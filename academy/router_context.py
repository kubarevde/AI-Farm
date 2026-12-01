"""Context selection for routed tasks. Stable lexical scoring and exact byte budgets."""
import json
import re

from .curriculum import LESSONS, assignment, solve
from . import factory

RELEVANCE_POLICY="verified-lexical/v1"

WORDS=re.compile(r"[^\W\d_]{3,}",re.UNICODE)


def words(text):
    return set(WORDS.findall(text.casefold()))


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


def memory(db,role,project,query,budget,limit):
    rows=db.execute("""SELECT m.id,m.body,m.category,m.scope,m.version FROM memory m
        WHERE m.status='verified' AND ((scope='individual' AND owner=?) OR scope='collective' OR (scope='project' AND owner=?))
        AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.id=m.origin AND r.mode!='practice')
        AND NOT EXISTS (SELECT 1 FROM memory n WHERE n.family=m.family AND n.version>m.version AND n.status='verified')""",(role,project))
    ranked=[]
    for row in rows:
        tokens=words(row["body"])
        common=len(query & tokens)
        if not common:
            continue
        score=round(common/(max(1,len(tokens))*max(1,len(query)))**.5,5)
        ranked.append((score,row["id"],dict(row)))
    ranked.sort(key=lambda t:(-t[0],t[1]))
    selected=[]
    seen=[]
    for score,_,row in ranked:
        tokens=words(row["body"])
        if any(len(tokens & old)*5>=len(tokens | old)*4 for old in seen):
            continue
        item=dict(row,relevance=score)
        if len(json.dumps([*selected,item],ensure_ascii=False).encode())>budget:
            continue
        selected.append(item)
        seen.append(tokens)
        if len(selected)==limit:
            break
    return selected


def parts(data,strategy):
    if strategy!="decompose":
        return [data]
    rows=data["records"]
    middle=len(rows)//2
    return [dict(data,records=rows[:middle]),dict(data,records=rows[middle:])]
