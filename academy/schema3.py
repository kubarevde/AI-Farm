"""Аддитивное обновление схемы 0.2. Исторические ID и ссылки остаются действительными."""
import uuid


def apply(db):
    for spec in ("module TEXT NOT NULL DEFAULT 'base'","job_role TEXT NOT NULL DEFAULT 'executor'",
                 "slot TEXT REFERENCES slots(id)","environment TEXT NOT NULL DEFAULT '{}'",
                 "prompt_hash TEXT","issue TEXT"):
        db.execute("ALTER TABLE runs ADD COLUMN "+spec)
    for spec in ("uid TEXT","module TEXT NOT NULL DEFAULT 'base'","parent_id INTEGER REFERENCES skills(id)",
                 "spec TEXT NOT NULL DEFAULT '{}'"):
        db.execute("ALTER TABLE skills ADD COLUMN "+spec)
    for row in db.execute("SELECT id FROM skills").fetchall():
        db.execute("UPDATE skills SET uid=? WHERE id=?",(str(uuid.uuid4()),row[0]))
    db.execute("CREATE TABLE practice_evidence(skill INTEGER NOT NULL REFERENCES skills(id),run TEXT NOT NULL REFERENCES runs(id),PRIMARY KEY(skill,run))")
    db.execute("INSERT INTO practice_evidence SELECT id,created_run FROM skills")
    db.execute("CREATE UNIQUE INDEX skill_uid ON skills(uid)")
    db.execute("DROP INDEX active_role")
    db.execute("CREATE UNIQUE INDEX active_module ON skills(role,module) WHERE active=1")
    db.execute("ALTER TABLE programs ADD COLUMN module TEXT NOT NULL DEFAULT 'base'")
    db.execute("ALTER TABLE memory ADD COLUMN claim_key TEXT")
    db.execute("""CREATE TABLE series(id TEXT PRIMARY KEY,created TEXT NOT NULL,role TEXT NOT NULL,
        module TEXT NOT NULL,level INTEGER NOT NULL,project TEXT NOT NULL,size INTEGER NOT NULL,
        profiles TEXT NOT NULL,memory TEXT NOT NULL,skill INTEGER REFERENCES skills(id),previous INTEGER REFERENCES skills(id),design TEXT NOT NULL)""")
    db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY,series TEXT NOT NULL REFERENCES series(id),ordinal INTEGER NOT NULL,payload TEXT NOT NULL,UNIQUE(series,ordinal))")
    db.execute("CREATE TABLE slots(id TEXT PRIMARY KEY,case_id INTEGER NOT NULL REFERENCES cases(id),model TEXT NOT NULL,arm TEXT NOT NULL,UNIQUE(case_id,model,arm))")
    db.execute("CREATE UNIQUE INDEX completed_slot ON runs(slot) WHERE slot IS NOT NULL AND status IN ('running','passed','failed')")
    db.execute("""CREATE TABLE examples(run TEXT PRIMARY KEY REFERENCES runs(id),provenance TEXT NOT NULL,
        rights TEXT NOT NULL DEFAULT '[]',basis TEXT NOT NULL DEFAULT '',approved TEXT)""")
    db.execute("CREATE INDEX profile_history ON runs(role,module,level,mode)")
    db.execute("PRAGMA user_version=3")
