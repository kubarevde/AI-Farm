"""Single verified-memory boundary with versioned ranking policies."""
import json
import re

RECENT="verified-recent/v1"
LEXICAL="verified-lexical/v1"
WORDS=re.compile(r"[^\W\d_]{3,}",re.UNICODE)


def words(text):
    return set(WORDS.findall(text.casefold()))


def search(db,role,project,*,policy=RECENT,query=None,budget=1800,limit=8,usage_tiebreak=False):
    base="""FROM memory m WHERE m.status='verified'
        AND ((m.scope='individual' AND m.owner=?) OR m.scope='collective' OR (m.scope='project' AND m.owner=?))
        AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.id=m.origin AND r.mode!='practice')
        AND NOT EXISTS (SELECT 1 FROM memory newer WHERE newer.family=m.family AND newer.version>m.version AND newer.status='verified')"""
    columns="m.id,m.category,m.body,m.version,m.scope"
    args=(role,project)
    if policy==RECENT:
        query_sql=f"SELECT {columns},m.origin,m.checked_by {base} ORDER BY (m.checked_by='grader/v1'), m.id DESC LIMIT ?"
        return [dict(row) for row in db.execute(query_sql,(*args,limit))]
    if policy!=LEXICAL:
        raise ValueError("Unknown memory ranking policy")
    performance={}
    if usage_tiebreak:
        outcomes=db.execute("""SELECT json_each.value AS id, sum(result.status='passed'), count(*)
              FROM (SELECT context,status FROM runs WHERE role=? AND project=? AND mode IN ('exam','diagnostic','routed','team')
                    AND status IN ('passed','failed') ORDER BY rowid DESC LIMIT 128) AS result,
                    json_each(result.context) GROUP BY json_each.value""",args)
        performance={r[0]:(r[1],r[2]) for r in outcomes}
    ranked=[]
    for row in db.execute(f"SELECT {columns} {base}",args):
        tokens=words(row["body"])
        common=len(query & tokens)
        if common:
            score=round(common/(max(1,len(tokens))*max(1,len(query)))**.5,5)
            passed,count=performance.get(row["id"],(0,0))
            observed=passed/count if count else -1
            ranked.append((-score,-observed,row["id"],dict(row),tokens))
    ranked.sort(key=lambda t:t[:3])
    selected=[]
    seen=[]
    for score,_,_,row,tokens in ranked:
        if any(len(tokens & prior)*5>=len(tokens | prior)*4 for prior in seen):
            continue
        item=dict(row,relevance=-score)
        if len(json.dumps([*selected,item],ensure_ascii=False).encode())>budget:
            continue
        selected.append(item)
        seen.append(tokens)
        if len(selected)==limit:
            break
    return selected
