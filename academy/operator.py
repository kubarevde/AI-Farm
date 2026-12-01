"""Read-only projections for the operator panel. No payloads or credentials."""
from contextlib import closing

VERSION = "0.8.7"
LEDGER = """count(*) calls, coalesce(sum(r.units),0) tokens,
    coalesce(sum(CASE WHEN r.metering='reported' THEN r.units ELSE 0 END),0) reported_tokens,
    coalesce(sum(CASE WHEN r.metering='reserve' THEN r.units ELSE 0 END),0) reserved_tokens,
    coalesce(sum(r.cost_micro),0) estimate,
    coalesce(sum(CASE WHEN r.status='running' OR r.metering='reserve'
        OR u.outcome IN ('unknown_outcome','stopped_unknown','response_model_mismatch') THEN r.cost_micro ELSE 0 END),0) reserve,
    coalesce(sum(r.status='interrupted' OR u.outcome IN ('unknown_outcome','stopped_unknown','response_model_mismatch')
        OR (r.status IN ('error','stopped') AND r.http_status IS NULL AND r.metering='reserve')),0) unknown"""


def summary(db, now):
    counters = dict(db.execute("""SELECT
        (SELECT count(*) FROM memory WHERE status='verified') knowledge,
        (SELECT count(*) FROM skills WHERE active=1) skills,
        (SELECT count(*) FROM tool_versions WHERE active=1) tools,
        (SELECT count(*) FROM academy_sessions WHERE state='active' AND deadline>?) training""", (now,)).fetchone())
    return {"version":VERSION, **counters}


def resources(academy):
    day = academy.clock().astimezone(academy.zone).date().isoformat()
    month = day[:7]
    source = "FROM runs r LEFT JOIN api_usage u ON u.run=r.id WHERE r.model!='simulator'"
    with closing(academy.connect()) as db:
        data = {"day":dict(db.execute(f"SELECT {LEDGER} {source} AND r.day=?", (day,)).fetchone()),
                "month":dict(db.execute(f"SELECT {LEDGER} {source} AND r.day LIKE ?", (month+"%",)).fetchone())}
        # Fixed projections, all labels are ordinary escaped data in the client.
        groups = {
            "providers":"coalesce((SELECT p.label FROM api_providers p WHERE p.id=u.provider), r.model)",
            "models":"r.label",
            "projects":"r.project",
            "sessions":"(SELECT s.goal || ' · v' || s.version FROM academy_attempts a JOIN academy_sessions s ON s.id=a.session WHERE a.run=r.id)",
        }
        data["groups"] = {
            key:[dict(r) for r in db.execute(f"""SELECT {field} label,{LEDGER} {source} AND r.day LIKE ?
                GROUP BY {field}, {('coalesce(u.provider,r.model)' if key=='providers' else 'r.model' if key=='models' else '(SELECT a.session FROM academy_attempts a WHERE a.run=r.id)' if key=='sessions' else 'r.project')}
                HAVING label IS NOT NULL ORDER BY estimate DESC,calls DESC,label LIMIT 100""", (month+"%",))]
            for key,field in groups.items()
        }
        data["project_caps"] = [dict(r) for r in db.execute("SELECT project,monthly_micro FROM project_caps ORDER BY project LIMIT 100")]
    return {**data,"date":day,"period":month,"daily_micro":academy.farm_money,"monthly_micro":academy.farm_monthly,
            "daily_tokens":academy.daily}


def approvals(academy):
    now = academy.clock().isoformat()
    queries = {
        "programs":("SELECT id,goal label FROM academy_sessions WHERE state='draft' ORDER BY rowid DESC LIMIT 50", ()),
        "training":("""SELECT DISTINCT s.id,s.goal label FROM academy_sessions s
            WHERE s.state='active' AND s.deadline>? AND (EXISTS (SELECT 1 FROM academy_attempts a WHERE a.session=s.id AND state='awaiting')
            OR EXISTS (SELECT 1 FROM academy_units u WHERE u.session=s.id AND u.phase=6)) ORDER BY s.rowid DESC LIMIT 50""", (now,)),
        "diagnostics":("""SELECT d.id,m.external label FROM api_diagnostics d JOIN api_models m ON m.id=d.model
            WHERE EXISTS (SELECT 1 FROM json_each(d.slots) a WHERE NOT EXISTS
                (SELECT 1 FROM runs r WHERE r.id=json_extract(a.value,'$.run'))) ORDER BY d.rowid DESC LIMIT 50""", ()),
        "plans":("""SELECT w.id,json_extract(t.spec,'$.goal') label FROM workspaces w JOIN teams t ON t.id=w.id
            WHERE t.stopped=0 AND t.deadline>? AND ((w.plan IS NOT NULL AND w.approved IS NULL) OR EXISTS
                (SELECT 1 FROM dynamic_plans d WHERE d.task=t.id AND d.approved IS NULL
                 AND d.version=(SELECT max(version) FROM dynamic_plans WHERE task=t.id)))
            ORDER BY w.rowid DESC LIMIT 50""", (now,)),
        "requests":("""SELECT DISTINCT t.id,json_extract(t.spec,'$.goal') label FROM dynamic_previews p
            JOIN teams t ON t.id=p.task WHERE p.expires>? AND p.used IS NULL AND t.deadline>? AND t.stopped=0
            AND p.version=(SELECT max(version) FROM dynamic_plans WHERE task=t.id AND approved IS NOT NULL)
            ORDER BY t.rowid DESC LIMIT 50""", (now,now)),
        "documents":("""SELECT t.id,json_extract(t.spec,'$.goal') label FROM bundle_plans b
            JOIN teams t ON t.id=b.workspace WHERE t.stopped=0 AND t.deadline>? AND
            b.version=(SELECT max(version) FROM bundle_plans WHERE workspace=t.id) AND EXISTS
            (SELECT 1 FROM team_nodes n WHERE n.team=t.id AND ((n.id='reconcile' AND n.status='done' AND b.approval IS NULL)
                OR (n.id='verify' AND n.status='done' AND b.professional IS NULL)))
            ORDER BY t.rowid DESC LIMIT 50""",(now,)),
        "skills":("""SELECT s.id,s.role label FROM skills s JOIN runs r ON r.id=s.created_run WHERE s.active=0
            AND s.verified_run IS NOT NULL AND coalesce(json_extract(r.environment,'$.evaluation_kind'),'model')!='fixture'
            AND NOT EXISTS (SELECT 1 FROM skills a WHERE a.role=s.role AND a.module=s.module AND a.active=1 AND a.version>=s.version)
            ORDER BY s.id DESC LIMIT 50""", ()),
        "tools":("""SELECT id, need label FROM tool_versions WHERE approved IS NULL AND json_extract(report,'$.total')>0
                    AND json_extract(report,'$.total')=json_extract(report,'$.passed') ORDER BY id DESC LIMIT 50""", ()),
    }
    with closing(academy.connect()) as db:
        return {key:[dict(row) for row in db.execute(sql,args)] for key,(sql,args) in queries.items()}
