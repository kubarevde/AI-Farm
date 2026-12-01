"""Bundle plan validation and operator controls within the saved workspace DAG."""
from contextlib import closing
from hashlib import sha256
import json

from . import document_bundle as bundle, router, teams
from .management import Problem, string

# Node contracts specify direct graph requirements and exact durable input/output types.
CONTRACTS={
    "unpack": (("propose",),("source",),"bundle_original"),
    "registry": (("unpack",),("bundle_original",),"bundle_registry"),
    "index": (("unpack",),("bundle_original",),"bundle_index"),
    "extract": (("index",),("bundle_index",),"bundle_facts"),
    "reconcile": (("extract","registry"),("bundle_facts","bundle_registry"),"bundle_proposal"),
    "review": (("reconcile",),("bundle_proposal",),"approval"),
    "edit": (("review",),("bundle_original","bundle_proposal","approval"),"working"),
    "verify": (("edit",),("bundle_original","working","bundle_proposal"),"report"),
    "accept": (("verify",),("report",),"professional_review"),
    "export": (("accept",),("bundle_original","working","bundle_registry","bundle_proposal","report","professional_review"),"archive"),
}
CACHED={"bundle_original","bundle_registry","bundle_index"}
VIEWS={"registry":"bundle_registry","facts":"bundle_facts","issues":"bundle_proposal","verification":"report"}
RETRY_LIMIT=2


def migrate(db):
    db.execute("""CREATE TABLE bundle_plans(workspace TEXT NOT NULL REFERENCES workspaces(id),
        version INTEGER NOT NULL, config TEXT NOT NULL, created TEXT NOT NULL, approval TEXT, professional TEXT,
        PRIMARY KEY(workspace,version))""")
    db.execute("""CREATE TABLE bundle_retries(workspace TEXT NOT NULL, version INTEGER NOT NULL, node TEXT NOT NULL,
        attempts INTEGER NOT NULL, PRIMARY KEY(workspace,version,node),
        FOREIGN KEY(workspace,version) REFERENCES bundle_plans(workspace,version))""")
    db.execute("""CREATE TABLE bundle_consents(workspace TEXT NOT NULL, version INTEGER NOT NULL, digest TEXT NOT NULL,
        provider TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(workspace,version,digest,provider),
        FOREIGN KEY(workspace,version) REFERENCES bundle_plans(workspace,version))""")
    db.execute("DROP TRIGGER immutable_workspace_source")
    db.execute("""CREATE TRIGGER immutable_workspace_source BEFORE DELETE ON workspace_files
        WHEN old.kind IN ('source','bundle_original') BEGIN SELECT raise(ABORT,'immutable workspace source'); END""")
    db.execute("PRAGMA user_version=10")


def validate_graph(graph):
    if list(graph)!=["propose",*CONTRACTS]:
        raise Problem("Неизвестный состав графа комплекта.",409)
    available={"source"}
    for stage,(needs,inputs,output) in CONTRACTS.items():
        node=graph[stage]
        if (node["kind"]!="bundle_"+stage or node["needs"]!=list(needs)
                or stage in needs or node.get("inputs")!=list(inputs) or node.get("output")!=output
                or any(t not in available for t in inputs)):
            raise Problem("Несовместимые зависимости или типы графа.",409)
        available.add(output)
    if "report" not in available or graph["verify"]["role"]==graph["edit"]["role"]:
        raise Problem("Граф требует независимую проверку.",409)


def find(db,key):
    return db.execute("SELECT * FROM bundle_plans WHERE workspace=? ORDER BY version DESC LIMIT 1",(key,)).fetchone()


def is_bundle(row):
    return row["spec"].get("workflow")=="bundle"


def require(row):
    if not is_bundle(row):
        raise Problem("Ожидается рабочее пространство комплекта.",409)


def require_revision(row,req):
    if type(req.get("revision")) is not int or row["revision"]!=req["revision"]:
        raise Problem("Откройте актуальную версию плана.",409)


def configure(academy,req):
    from . import workspaces as w
    key=router.key(req.get("id"))
    config=bundle.configure(req)
    with academy.transaction() as db:
        workspace=w.get(db,key)
        row=teams.find(db,key)
        require(row)
        w.active(academy,row)
        require_revision(row,req)
        graph=teams.nodes(db,key)
        validate_graph(graph)
        current=find(db,key)
        if current and current["config"]==teams.encode(config):
            return {"version":current["version"]}
        if (current and current["version"]>=3 or graph["export"]["status"]=="done"
                or any(n["status"]=="running" for n in graph.values())):
            raise Problem("Перепланирование недоступно или исчерпан предел версий.",409)
        if current:
            version=current["version"]+1
            if graph["registry"]["status"]=="done":
                names={f["name"] for f in w.files(db,key,"bundle_original")}
                if set(config["authority"]+config["exclude"])-names:
                    raise Problem("В комплекте нет указанного документа.",409)
            for name in ("extract","reconcile","review","edit","verify","accept","export"):
                teams.acknowledge(db,academy,row,graph[name],{"version":version},"pending")
        else:
            version=1
            source=w.files(db,key,"source")
            if len(source)!=1 or not source[0]["name"].casefold().endswith(".zip"):
                raise Problem("Загрузите один ZIP с документами DOCX.")
            plan={"workflow":"bundle","inputs":[source[0]["id"]]}
            db.execute("UPDATE workspaces SET plan=?,approved=? WHERE id=?",
                       (teams.encode(plan),academy.clock().isoformat(),key))
            teams.acknowledge(db,academy,row,graph["propose"],{"inspection_only":True})
        db.execute("INSERT INTO bundle_plans VALUES(?,?,?,?,NULL,NULL)",
                   (key,version,teams.encode(config),academy.clock().isoformat()))
        teams.event(db,academy,key,"bundle_plan",f"Версия {version}")
    return {"version":version}


def item_version(kind,version):
    return 1 if kind in CACHED else version+1 if kind=="working" else version


def artifacts(db,key,kind,version):
    from .workspaces import files
    return [f for f in files(db,key,kind) if f["version"]==item_version(kind,version)]


def job_inputs(db,row,node,w,job,graph):
    from .workspaces import readable
    key=row["id"]
    validate_graph(graph)
    stage=node["id"]
    if stage in ("review","accept"):
        raise Problem("Для правок требуется отдельное утверждение.",409)
    current=find(db,key)
    if not current:
        raise Problem("Сначала зафиксируйте схему комплекта.",409)
    version=current["version"]
    job.update(config=json.loads(current["config"]),version=version,requirements=w["requirements"])
    inputs=CONTRACTS[stage][1]
    originals=[]
    reports=[]
    working=[]
    for kind in inputs:
        if kind=="approval":
            found=artifacts(db,key,"bundle_proposal",version)
            if not current["approval"] or len(found)!=1 or current["approval"]!=found[0]["sha256"]:
                raise Problem("Утверждение относится к другой версии предложения.",409)
        elif kind=="professional_review":
            if not current["professional"]:
                raise Problem("Требуется решение о профессиональной приёмке.",409)
            job["professional"]=json.loads(current["professional"])
        elif kind=="source":
            originals=[readable(db,key,fid,("source",)) for fid in job["inputs"]]
        elif kind=="bundle_original":
            originals=artifacts(db,key,kind,version)
            if not originals:
                raise Problem("Комплект исходных документов отсутствует.",409)
        elif kind=="working":
            working=artifacts(db,key,kind,version)
        else:
            found=artifacts(db,key,kind,version)
            if len(found)!=1:
                raise Problem("Отсутствует обязательный типизированный результат.",409)
            reports+=found
    return job,originals,working,reports


def approve(academy,req):
    from . import workspaces as w
    key=router.key(req.get("id"))
    with academy.transaction() as db:
        row=teams.find(db,key)
        require(row)
        w.active(academy,row)
        require_revision(row,req)
        current=find(db,key)
        graph=teams.nodes(db,key)
        node=graph["review"]
        if not current or not teams.ready(academy,row,node,graph) or current["version"]!=req.get("version"):
            raise Problem("Решение должно относиться к актуальному плану.",409)
        proposals=artifacts(db,key,"bundle_proposal",current["version"])
        if len(proposals)!=1 or proposals[0]["sha256"]!=req.get("digest"):
            raise Problem("Утверждён другой экземпляр предложения.",409)
        db.execute("UPDATE bundle_plans SET approval=? WHERE workspace=? AND version=?",
                   (proposals[0]["sha256"],key,current["version"]))
        teams.acknowledge(db,academy,row,node,{"digest":proposals[0]["sha256"],"version":current["version"]})
    return {"version":current["version"]}


def accept(academy,req):
    from . import workspaces as w
    key=router.key(req.get("id"))
    verdict=req.get("verdict")
    if verdict not in ("approved","release_with_notes"):
        raise Problem("Укажите решение по профессиональной проверке.")
    note=string(req.get("note"),1000)
    with academy.transaction() as db:
        row=teams.find(db,key)
        require(row)
        w.active(academy,row)
        require_revision(row,req)
        current=find(db,key)
        graph=teams.nodes(db,key)
        node=graph["accept"]
        if not current or current["version"]!=req.get("version") or not teams.ready(academy,row,node,graph):
            raise Problem("Завершите техническую проверку актуальной версии.",409)
        unresolved=graph["verify"]["result"]["unresolved"]
        if unresolved and verdict=="approved":
            raise Problem("Для выпуска с открытыми вопросами укажите решение с оговорками.",409)
        decision={"version":current["version"],"verdict":verdict,"note":note,"unresolved":unresolved,
                  "at":academy.clock().isoformat()}
        db.execute("UPDATE bundle_plans SET professional=? WHERE workspace=? AND version=?",
                   (teams.encode(decision),key,current["version"]))
        teams.acknowledge(db,academy,row,node,decision)
    return decision


def control(academy,req):
    from . import workspaces as w
    key=router.key(req.get("id"))
    stage=req.get("node")
    action=req.get("action")
    if not isinstance(stage,str) or stage not in CONTRACTS or action not in ("cancel","retry"):
        raise Problem("Неизвестное действие или этап.")
    with academy.transaction() as db:
        row=teams.find(db,key)
        require(row)
        w.active(academy,row)
        require_revision(row,req)
        graph=teams.nodes(db,key)
        node=graph[stage]
        current=find(db,key)
        if not current or graph["export"]["status"]=="done":
            raise Problem("План недоступен для этого действия.",409)
        if action=="cancel":
            if node["status"]!="pending":
                raise Problem("Отдельно отменяется только ожидающий этап. Активную работу можно остановить целиком.",409)
            teams.acknowledge(db,academy,row,node,{"manual":True},"cancelled")
            teams.cancel_descendants(db,academy,row)
        else:
            if (node["status"] not in ("failed","cancelled") and not (stage=="verify" and node["status"]=="done")):
                raise Problem("Этот этап нельзя повторить.",409)
            if any(graph[n]["status"]!="done" for n in node["needs"]) or any(n["status"]=="running" for n in graph.values()):
                raise Problem("Сначала завершите зависимости и активные этапы.",409)
            version=current["version"]
            previous=db.execute("SELECT attempts FROM bundle_retries WHERE workspace=? AND version=? AND node=?",
                                (key,version,stage)).fetchone()
            if previous and previous[0]>=RETRY_LIMIT:
                raise Problem("Исчерпан лимит повторных проверок этапа.",409)
            db.execute("""INSERT INTO bundle_retries VALUES(?,?,?,1)
                ON CONFLICT(workspace,version,node) DO UPDATE SET attempts=attempts+1""",(key,version,stage))
            reopen={stage}
            if stage=="verify" and graph["accept"]["status"]=="done":
                db.execute("UPDATE bundle_plans SET professional=NULL WHERE workspace=? AND version=?",(key,version))
                teams.acknowledge(db,academy,row,graph["accept"],{"retry":True},"pending")
            for candidate in graph.values():
                affected=any(parent in reopen for parent in candidate["needs"])
                if candidate["id"]==stage or (affected and candidate["status"]=="cancelled" and
                                             not candidate["result"].get("manual")):
                    teams.acknowledge(db,academy,row,candidate,{"retry":True},"pending")
                    reopen.add(candidate["id"])
    return {"id":key}


def load(academy,key,kind):
    with closing(academy.connect()) as db:
        row=teams.find(db,key)
        require(row)
        current=find(db,key)
        stage=next((key for key,contract in CONTRACTS.items() if contract[2]==kind),None)
        node=teams.nodes(db,key).get(stage)
        records=artifacts(db,key,kind,current["version"]) if current and node and node["status"]=="done" else []
    if len(records)!=1:
        raise Problem("Результат этапа пока недоступен.",404)
    item=records[0]
    if item["size"]>bundle.INDEX_LIMIT:
        raise Problem("Результат превышает предел просмотра.",413)
    with academy.storage.read(item) as source:
        return json.load(source),item,current["version"],row["revision"]


def view(academy,key,kind,query,offset=0):
    if kind=="context":
        index,item,version,revision=load(academy,key,"bundle_index")
        query=string(query,240)
        payload={"fragments":bundle.fragments(index,query,limit=bundle.CONTEXT_LIMIT-32)}
        serialized=bundle.encode(payload)
        return {"payload":payload,"bytes":len(serialized),"digest":sha256(serialized).hexdigest(),
                "version":version,"revision":revision}
    if kind not in VIEWS:
        raise Problem("Неизвестный вид результата.",404)
    data,item,version,_=load(academy,key,VIEWS[kind])
    result={"version":version,"sha256":item["sha256"]}
    if kind=="facts":
        result.update(items=data[offset:offset+50],total=len(data))
    else:
        result["data"]=data
    return result


def consent(academy,req):
    key=router.key(req.get("id"))
    profile=string(req.get("profile"),80)
    model=academy.models.get(profile,{})
    if profile=="simulator" or not model.get("enabled") or "workspace" not in model.get("scenarios",[]):
        raise Problem("Укажите профиль провайдера.")
    data=view(academy,key,"context",req.get("query"))
    if data["digest"]!=req.get("digest") or not data["payload"]["fragments"]:
        raise Problem("Согласие должно относиться к показанному набору фрагментов.",409)
    with academy.transaction() as db:
        row=teams.find(db,key)
        require_revision(row,req)
        if row["revision"]!=data["revision"]:
            raise Problem("Предварительный просмотр устарел.",409)
        db.execute("INSERT OR IGNORE INTO bundle_consents VALUES(?,?,?,?,?)",
                   (key,data["version"],data["digest"],profile,academy.clock().isoformat()))
        teams.event(db,academy,key,"bundle_consent",f"{profile} · {data['digest']}")
    return {"digest":data["digest"],"recorded":True}
