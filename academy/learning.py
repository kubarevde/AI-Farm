"""Изменения SQLite поверх исходных таблиц. Все DDL выполняются в одной транзакции."""
from collections import Counter
from . import schema3


def migrate(db, storage):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > 10:
        raise ValueError("База создана более новой версией AI Academy.")
    if version == 10:
        return
    if version < 2:
        migrate_v2(db)
    if version < 3:
        schema3.apply(db)
    if version < 4:
        from . import factory
        factory.migrate(db)
    if version < 5:
        from . import router
        router.migrate(db)
    if version < 6:
        from . import selfdev
        selfdev.migrate(db)
    if version < 7:
        from . import teams
        teams.migrate(db)
    if version < 8:
        from . import workspaces
        workspaces.migrate(db)
    if version < 9:
        from . import storage as storage_schema
        storage_schema.migrate(db,storage)
    from . import bundle_control
    bundle_control.migrate(db)


def migrate_v2(db):
    for spec in ["level INTEGER NOT NULL DEFAULT 1", "retry_of TEXT REFERENCES runs(id)",
                 "baseline TEXT REFERENCES runs(id)", "project TEXT NOT NULL DEFAULT 'AI Academy'", "skill_id INTEGER REFERENCES skills(id)",
                 "context TEXT NOT NULL DEFAULT '[]'", "controls TEXT NOT NULL DEFAULT '{}'", "metrics TEXT", "request_key TEXT"]:
        db.execute("ALTER TABLE runs ADD COLUMN "+spec)
    db.execute("ALTER TABLE skills ADD COLUMN active INTEGER NOT NULL DEFAULT 0")
    db.execute("""ALTER TABLE skills ADD COLUMN tools TEXT NOT NULL DEFAULT '["grader/v1"]'""")
    db.execute("""ALTER TABLE skills ADD COLUMN permissions TEXT NOT NULL DEFAULT '["exercise.read","answer.submit"]'""")
    db.execute("CREATE UNIQUE INDEX active_role ON skills(role) WHERE active=1")
    db.execute("""CREATE TABLE memory(id INTEGER PRIMARY KEY, family TEXT NOT NULL, version INTEGER NOT NULL,
        scope TEXT NOT NULL, owner TEXT NOT NULL, category TEXT NOT NULL, body TEXT NOT NULL, origin TEXT NOT NULL,
        status TEXT NOT NULL, checked_by TEXT, created TEXT NOT NULL, UNIQUE(family,version))""")
    db.execute("""CREATE TABLE programs(role TEXT PRIMARY KEY, goal TEXT NOT NULL, level INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE events(id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL)""")
    db.execute("CREATE TABLE switches(id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL)")
    db.execute("INSERT INTO switches VALUES(1,0)")
    db.execute("CREATE TABLE cooldowns(provider TEXT PRIMARY KEY, until_at TEXT NOT NULL)")
    db.execute("CREATE INDEX memory_lookup ON memory(scope,owner,status)")
    db.execute("PRAGMA user_version=2")


def record_event(db, at, kind, detail):
    db.execute("INSERT INTO events(at,kind,detail) VALUES(?,?,?)",(at.isoformat(),kind,detail))


RECENT_MEMORY_POLICY = "verified-recent/v1"

def context_for(db, role, project):
    return [dict(r) for r in db.execute("""SELECT m.id,m.category,m.body,m.version,m.origin,m.checked_by,m.scope FROM memory m
        WHERE m.status='verified' AND NOT EXISTS
        (SELECT 1 FROM runs provenance WHERE provenance.id=m.origin AND provenance.mode!='practice') AND ((m.scope='individual' AND m.owner=?) OR m.scope='collective'
        OR (m.scope='project' AND m.owner=?)) AND NOT EXISTS
        (SELECT 1 FROM memory newer WHERE newer.family=m.family AND newer.version>m.version AND newer.status='verified')
        ORDER BY (m.checked_by='grader/v1'), m.id DESC LIMIT 8""",(role,project))]


def metrics(expected, answer, elapsed, passed):
    raw = answer.get("ids") if isinstance(answer,dict) else None
    valid = isinstance(raw,list) and all(isinstance(x,str) for x in raw)
    ids = raw if valid else []
    # Levenshtein: минимальное число вставок, удалений и замен для исправления ответа.
    row = list(range(len(expected)+1))
    for i,item in enumerate(ids,1):
        nxt = [i]
        for j,ref in enumerate(expected,1):
            nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(item!=ref)))
        row = nxt
    hits = sum((Counter(expected) & Counter(ids)).values())
    checks = [valid,valid and Counter(ids)==Counter(expected),valid and ids==expected]
    return dict(quality=round(100*(2*hits/max(1,len(expected)+len(ids))),1) if ids or expected else 100*int(valid),
                errors=sum(not x for x in checks), requirements=sum(checks), corrections=row[-1]+int(not valid),
                seconds=round(elapsed,4), independent=int(passed))


def observations(db, run, role, mode, status, now):
    if mode != "practice" or status not in ("passed","failed"):
        return
    # Только наблюдение о конкретном занятии. Утверждения модели требуют рецензии.
    row = db.execute("SELECT label,note FROM runs WHERE id=?",(run,)).fetchone()
    category = "experiment" if status=="passed" else "error"
    body = f"{row['label']}, {mode}. {row['note']}"
    if db.execute("SELECT 1 FROM memory WHERE owner=? AND body=? AND category=? AND checked_by='grader/v1'",(role,body[:800],category)).fetchone():
        return
    db.execute("""INSERT INTO memory(family,version,scope,owner,category,body,origin,status,checked_by,created)
        VALUES(?,1,'individual',?,?,?,?,'verified','grader/v1',?)""",(run,role,category,body[:800],run,now.isoformat()))


def comparison(before, after):
    if not before or not after:
        return "pending"
    # Заданные рубрикой показатели качества. Затраты и задержка сравниваются отдельно.
    deltas=[after["quality"]-before["quality"],after["requirements"]-before["requirements"],
            before["corrections"]-after["corrections"],after["independent"]-before["independent"]]
    better=any(x>0 for x in deltas)
    worse=any(x<0 for x in deltas)
    if better and worse:
        return "mixed"
    if better:
        return "improved"
    if worse:
        return "declined"
    return "same"
