"""Persistent provider/catalog administration and managed usage on Academy runs."""
from contextlib import closing, contextmanager
from datetime import timedelta
from hashlib import sha256
import json
from uuid import uuid4

from . import managed_transport, provider_secrets
from .management import Problem, string

PRESET="https://api.reformboss.com/v1"
SCENARIOS=("academy","router","team","workspace","orchestration","factory","selfdev")
KINDS=("unknown","text","multimodal","specialized")
STATUSES={400:"invalid_request",401:"authorization",402:"insufficient_quota",403:"access_denied",
          413:"request_too_large",429:"rate_limit",503:"upstream_unavailable",504:"unknown_outcome"}
BLOCKING={"authorization","insufficient_quota","access_denied","unknown_outcome","response_model_mismatch"}
SIZE=512*1024
MAX_MODELS=512


def migrate(db):
    db.execute("""CREATE TABLE api_providers(id TEXT PRIMARY KEY, label TEXT NOT NULL, url TEXT NOT NULL,
        preset TEXT NOT NULL, account TEXT NOT NULL, settings TEXT NOT NULL, key_ref TEXT,
        enabled INTEGER NOT NULL, rev INTEGER NOT NULL DEFAULT 1, health TEXT NOT NULL DEFAULT 'unknown',
        checked TEXT, next_refresh TEXT, failures INTEGER NOT NULL DEFAULT 0, blocked TEXT, created TEXT NOT NULL)""")
    db.execute("""CREATE TABLE api_models(id TEXT PRIMARY KEY, provider TEXT NOT NULL REFERENCES api_providers(id),
        external TEXT NOT NULL, metadata TEXT NOT NULL, override TEXT NOT NULL DEFAULT '{}',
        allowed INTEGER NOT NULL DEFAULT 0, presence TEXT NOT NULL, seen TEXT NOT NULL, UNIQUE(provider,external))""")
    db.execute("""CREATE TABLE api_events(id INTEGER PRIMARY KEY, provider TEXT NOT NULL REFERENCES api_providers(id),
        at TEXT NOT NULL, action TEXT NOT NULL, code TEXT NOT NULL, detail TEXT)""")
    db.execute("""CREATE TABLE api_usage(run TEXT PRIMARY KEY REFERENCES runs(id), provider TEXT NOT NULL REFERENCES api_providers(id),
        account TEXT NOT NULL, model TEXT NOT NULL, project TEXT NOT NULL, day TEXT NOT NULL,
        reserved_tokens INTEGER NOT NULL, reserved_micro INTEGER NOT NULL, billing TEXT NOT NULL,
        outcome TEXT, elapsed REAL)""")
    db.execute("CREATE INDEX api_usage_window ON api_usage(account,day)")
    db.execute("CREATE INDEX api_event_provider ON api_events(provider,id)")
    db.execute("""CREATE TABLE api_diagnostics(id TEXT PRIMARY KEY, model TEXT NOT NULL REFERENCES api_models(id),
        environment TEXT NOT NULL, project TEXT NOT NULL, mode TEXT NOT NULL, slots TEXT NOT NULL, created TEXT NOT NULL)""")
    db.execute("CREATE TABLE api_blocks(scope TEXT PRIMARY KEY, code TEXT NOT NULL, created TEXT NOT NULL)")
    db.execute("""CREATE TABLE api_catalog_history(id INTEGER PRIMARY KEY,
        provider TEXT NOT NULL REFERENCES api_providers(id), at TEXT NOT NULL, inventory TEXT NOT NULL)""")
    db.execute("PRAGMA user_version=12")


def encode(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True)


def limit(value,low,high,name):
    if type(value) is not int or not low<=value<=high:
        raise Problem(f"Проверьте предел {name}.")
    return value


def event(db,academy,provider,action,code,detail=None):
    db.execute("INSERT INTO api_events(provider,at,action,code,detail) VALUES(?,?,?,?,?)",
               (provider,academy.clock().isoformat(),action,code,detail))


def find(db,id):
    if not isinstance(id,str) or not (row:=db.execute("SELECT * FROM api_providers WHERE id=?",(id,)).fetchone()):
        raise Problem("Поставщик не найден.",404)
    return dict(row)


def token(value):
    if not isinstance(value,str) or not 1<=len(value)<=200 or any(not 33<=ord(ch)<=126 for ch in value):
        raise Problem("Укажите точный идентификатор модели.")
    return value


def settings(data,prior=None):
    current=prior or {}
    result={}
    for name,default,low,high in (
        ("daily_calls",12,1,100000),("monthly_calls",120,1,1000000),("daily_tokens",16000,1,100000000),
        ("monthly_tokens",100000,1,1000000000),("daily_usd_micro",0,0,10**11),
        ("monthly_usd_micro",0,0,10**12),("parallel",1,1,8),("timeout",20,1,120),
        ("output",384,16,8192),("interval",0,0,86400),("catalog_interval",60,5,86400)):
        result[name]=limit(data.get(name,current.get(name,default)),low,high,name)
    result["billing"]=data.get("billing",current.get("billing","token"))
    if result["billing"] not in ("token","subscription"):
        raise Problem("Выберите оплату по токенам или подписку.")
    result["scenarios"]=data.get("scenarios",current.get("scenarios",[]))
    if not isinstance(result["scenarios"],list) or any(x not in SCENARIOS for x in result["scenarios"]):
        raise Problem("Неизвестный сценарий.")
    result["scenarios"]=sorted(set(result["scenarios"]))
    for flag in ("catalog_allowed","use_allowed"):
        result[flag]=data.get(flag,current.get(flag,False))
        if type(result[flag]) is not bool:
            raise Problem("Укажите явное разрешение.")
    result["terms"]=string(data.get("terms",current.get("terms","Условия не подтверждены")),300)
    if result["use_allowed"] and result["terms"]=="Условия не подтверждены":
        raise Problem("Укажите основание разрешённого использования.")
    if result["use_allowed"] and result["billing"]=="token" and (not result["daily_usd_micro"] or not result["monthly_usd_micro"]):
        raise Problem("Тарификация по токенам требует положительных денежных лимитов.")
    if result["catalog_interval"]<30:
        raise Problem("Для управляемых внешних поставщиков интервал каталога не меньше 30 секунд.")
    return result


@contextmanager
def changes(academy):
    # Publish the new in-memory snapshot under the same gate used by admissions.
    with academy.registry_lock:
        with academy.transaction() as db:
            yield db
        reload(academy)


def reload(academy):
    from . import adapters, admission, providers, router
    config=dict(academy.legacy_config)
    with closing(academy.connect()) as db:
        if db.execute("PRAGMA user_version").fetchone()[0]<12:
            return
        for record in db.execute("""SELECT m.*,p.url,p.label,p.account,p.settings,p.key_ref,p.enabled,p.blocked,p.rev,p.preset
                                     FROM api_models m JOIN api_providers p ON p.id=m.provider"""):
            policy=json.loads(record["settings"])
            observed=json.loads(record["metadata"])
            meta=observed|json.loads(record["override"])
            rates=("input_usd_micro_per_million","output_usd_micro_per_million")
            priced=all(meta.get(k) is not None for k in rates)
            chargeable=policy["billing"]=="token"
            key_path=provider_secrets.available(academy,record["key_ref"])
            enabled=bool(record["enabled"] and record["allowed"] and
                record["presence"]!="missing" and key_path and policy["use_allowed"] and policy["scenarios"]
                and observed.get("kind")!="specialized" and meta.get("kind") in ("text","multimodal") and meta.get("context")
                and (not chargeable or priced))
            source=sha256(("managed:"+record["provider"]+"\n"+record["external"]).encode()).hexdigest()
            c=dict(url=record["url"],model=record["external"], revision=meta.get("revision") or "unpublished",
                   generation={}, key_file=key_path, protocol="openai", source=source,
                   provider="managed:"+sha256(record["account"].encode()).hexdigest(), managed=record["provider"], provider_rev=record["rev"],
                   hours=[8,22], daily=policy["daily_tokens"], timeout=policy["timeout"], output=policy["output"],
                   scenarios=policy["scenarios"],enabled=enabled,strict_model=True, billing=policy["billing"],
                   parallel={k:policy["parallel"] for k in admission.DIMENSIONS},
                   daily_usd_micro=academy.farm_money,metered_remote=chargeable)
            for name in (*rates,"context","cost_rank","capacity_rank"):
                if meta.get(name) is not None:
                    c[name]=meta[name]
            if policy["interval"]:
                c["interval"]=policy["interval"]
            adapters.configure(c)
            c["pinned"] = bool(meta.get("revision") and meta["revision"] != "unpublished")
            router.configure(c)
            config[record["id"]]=c
    academy.registry_state=(config,providers.registry(config))


def save(academy,req):
    raw=req.get("settings",{})
    if not isinstance(raw,dict):
        raise Problem("Некорректные лимиты.")
    old_id=req.get("id")
    fresh_ref=None
    previous=None
    try:
        with changes(academy) as db:
            previous=find(db,old_id) if old_id is not None else None
            if previous:
                expected=req.get("rev")
                if type(expected) is not int or previous["rev"]!=expected:
                    raise Problem("Профиль изменился. Обновите карточку.",409)
                if running(db,old_id):
                    raise Problem("Для правки дождитесь окончания вызова или остановите поставщика.",409)
            elif db.execute("SELECT count(*) FROM api_providers").fetchone()[0]>=24:
                raise Problem("Достигнут предел поставщиков.",409)
            label=string(req.get("label",previous["label"] if previous else ""),80)
            preset=req.get("preset",previous["preset"] if previous else "openai")
            if preset not in ("openai","reformboss"):
                raise Problem("Неизвестный протокол подключения.")
            url=managed_transport.base_url(PRESET if preset=="reformboss" else req.get("url",previous["url"] if previous else ""))
            from urllib.parse import urlsplit
            friendly=string(req.get("account",previous["account"] if previous else urlsplit(url).hostname),80)
            account=friendly.casefold()
            policy=settings(raw,json.loads(previous["settings"]) if previous else None)
            changing_url=previous and previous["url"]!=url
            if changing_url:
                raise Problem("Для другого сетевого назначения добавьте отдельного поставщика.",409)
            if previous and account!=previous["account"] and db.execute("SELECT 1 FROM api_usage WHERE provider=? LIMIT 1",(old_id,)).fetchone():
                raise Problem("Группа аккаунта с историей расхода закреплена.",409)
            if "key" in req:
                fresh_ref=provider_secrets.write(academy,req["key"])
            ref=fresh_ref or (previous["key_ref"] if previous else None)
            if not ref:
                raise Problem("Для подключения требуется ключ.")
            id=old_id or uuid4().hex
            if previous:
                db.execute("UPDATE api_providers SET label=?,preset=?,account=?,settings=?,key_ref=?,health=CASE WHEN health='checking' THEN 'unknown' ELSE health END,rev=rev+1 WHERE id=?",
                           (label,preset,account,encode(policy),ref,id))
            else:
                db.execute("""INSERT INTO api_providers(id,label,url,preset,account,settings,key_ref,enabled,created)
                    VALUES(?,?,?,?,?,?,?,1,?)""",(id,label,url,preset,account,encode(policy),ref,academy.clock().isoformat()))
            event(db,academy,id,"configuration","rotated" if previous and fresh_ref else "saved")
    except BaseException:
        if fresh_ref:
            with closing(academy.connect()) as db:
                if not db.execute("SELECT 1 FROM api_providers WHERE key_ref=?",(fresh_ref,)).fetchone():
                    provider_secrets.remove(academy,fresh_ref)
        raise
    if previous and fresh_ref:
        provider_secrets.remove(academy,previous["key_ref"])
    return {"id":id}


def running(db,id):
    return db.execute("""SELECT 1 FROM api_usage u JOIN runs r ON r.id=u.run WHERE u.provider=? AND r.status='running'""",
                      (id,)).fetchone()


def toggle(academy,req):
    action=req.get("action")
    if action not in ("disable","enable","revoke","acknowledge"):
        raise Problem("Неизвестное действие.")
    with changes(academy) as db:
        row=find(db,req.get("id"))
        if action in ("enable","acknowledge") and not row["key_ref"]:
            raise Problem("Сначала сохраните новый ключ.",409)
        if action=="acknowledge" and running(db,row["id"]):
            raise Problem("Дождитесь остановки запроса.",409)
        if action=="revoke":
            db.execute("UPDATE api_providers SET enabled=0,key_ref=NULL,rev=rev+1 WHERE id=?",(row["id"],))
        elif action=="acknowledge":
            if any(running(db,p["id"]) for p in db.execute("SELECT id,url,account FROM api_providers")
                   if set(scopes(p)) & set(scopes(row))):
                raise Problem("Дождитесь запросов общего аккаунта.",409)
            db.execute("DELETE FROM api_blocks WHERE scope IN (?,?)",scopes(row))
            for peer in db.execute("SELECT id,account,url FROM api_providers").fetchall():
                if set(scopes(peer)) & set(scopes(row)):
                    db.execute("UPDATE api_providers SET blocked=?,health='unknown',rev=rev+1 WHERE id=?",
                               (blocked(db,peer),peer["id"]))
        else:
            db.execute("UPDATE api_providers SET enabled=?,rev=rev+1 WHERE id=?",(int(action=="enable"),row["id"]))
        event(db,academy,row["id"],"configuration",action)
    if action=="revoke":
        provider_secrets.remove(academy,row["key_ref"])
    return {"id":row["id"]}


def normalize(item):
    if not isinstance(item,dict):
        raise Problem("Каталог содержит неверный объект модели.")
    name=token(item.get("id"))
    modalities=item.get("modalities")
    if not isinstance(modalities,list):
        architecture=item.get("architecture")
        modalities=architecture.get("input_modalities",[]) if isinstance(architecture,dict) else []
    modes=sorted({x for x in modalities if isinstance(x,str) and x in ("text","image","audio","video")}) if isinstance(modalities,list) else []
    kind=item.get("type")
    if kind in ("image","video","audio","embedding","rerank"):
        kind="specialized"
    if kind not in KINDS:
        kind="multimodal" if "text" in modes and len(modes)>1 else "text" if modes==["text"] else "specialized" if modes else "unknown"
    output=item.get("output_modalities")
    if not output and isinstance(item.get("architecture"),dict):
        output=item["architecture"].get("output_modalities")
    if modes and "text" not in modes or isinstance(output,list) and output and "text" not in output:
        kind="specialized"
    meta={"kind":kind,"modalities":modes}
    for key,bounds in (("context",(128,4000000)),("input_usd_micro_per_million",(0,10**11)),
                       ("output_usd_micro_per_million",(0,10**11))):
        value=item.get(key)
        if key=="context" and value is None:
            value=item.get("context_length")
        if type(value) is int and bounds[0]<=value<=bounds[1]:
            meta[key]=value
    revision=item.get("revision")
    if isinstance(revision,str) and 1<=len(revision)<=100 and revision.isprintable():
        meta["revision"]=revision
    return name,meta


def parse_catalog(response):
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, list) or len(data) > MAX_MODELS:
        raise Problem("Каталог не соответствует ограничениям.")
    models, conflicts, occurrences = {}, set(), {}
    invalid = 0
    for raw in data:
        try:
            name, metadata = normalize(raw)
        except Problem:
            invalid += 1
            continue
        occurrences[name] = occurrences.get(name, 0) + 1
        if name in conflicts:
            continue
        if name in models and models[name] != metadata:
            conflicts.add(name)
            del models[name]
        else:
            models[name] = metadata
    return models, conflicts, invalid + sum(occurrences[name] for name in conflicts)


def put_model(db,academy,id,name,meta,presence):
    alias="m_"+sha256((id+"\n"+name).encode()).hexdigest()[:28]
    prior=db.execute("SELECT * FROM api_models WHERE id=?",(alias,)).fetchone()
    rev_changed=bool(prior and json.loads(prior["metadata"]).get("revision")!=meta.get("revision"))
    if prior and (prior["metadata"]!=encode(meta) or prior["presence"]!=presence):
        event(db,academy,id,"catalog","revision_changed" if rev_changed else "model_changed",alias)
    if not prior:
        event(db,academy,id,"catalog","model_added",alias)
    db.execute("""INSERT INTO api_models(id,provider,external,metadata,presence,seen) VALUES(?,?,?,?,?,?)
       ON CONFLICT(id) DO UPDATE SET metadata=excluded.metadata,presence=excluded.presence,seen=excluded.seen,
       allowed=CASE WHEN ? THEN 0 ELSE api_models.allowed END""",
       (alias,id,name,encode(meta),presence,academy.clock().isoformat(),rev_changed))
    return alias


def scopes(row):
    from urllib.parse import urlsplit
    return ("account:"+row["account"],"host:"+urlsplit(row["url"]).hostname)


def blocked(db,row):
    result=db.execute("SELECT code FROM api_blocks WHERE scope IN (?,?) ORDER BY created LIMIT 1",scopes(row)).fetchone()
    return result[0] if result else None


def block(db,academy,id,code):
    row=find(db,id)
    for scope in scopes(row):
        db.execute("INSERT OR IGNORE INTO api_blocks VALUES(?,?,?)",(scope,code,academy.clock().isoformat()))
    for member in db.execute("SELECT id,url,account,blocked FROM api_providers").fetchall():
        if set(scopes(row)) & set(scopes(member)):
            db.execute("UPDATE api_providers SET blocked=coalesce(blocked,?),health=coalesce(blocked,?) WHERE id=?",
                       (code,code,member["id"]))


def usable(db,model,config):
    id=config.get("managed")
    if not id:
        return True
    row=db.execute("""SELECT p.enabled,p.url,p.account,m.allowed,m.presence FROM api_providers p
                      JOIN api_models m ON m.provider=p.id WHERE p.id=? AND m.id=?""",(id,model)).fetchone()
    return bool(row and row["enabled"] and not blocked(db,row) and row["allowed"] and row["presence"]!="missing")


def require(db,model,config):
    if not usable(db,model,config):
        raise Problem("Модель или поставщик приостановлены.",409)


def refresh(academy,req):
    from . import providers, router
    with academy.transaction() as db:
        from . import control_center
        if control_center.gate(db):
            raise Problem("Внешние вызовы остановлены оператором.",409)
        network_stop=academy.network_cancel
        row=find(db,req.get("id"))
        policy=json.loads(row["settings"])
        now=academy.clock()
        if not row["enabled"] or not provider_secrets.available(academy,row["key_ref"]) or not policy["catalog_allowed"]:
            raise Problem("Подтвердите доступ к каталогу и сохраните ключ.",403)
        active_block=blocked(db,row)
        if active_block and active_block not in ("authorization","access_denied","insufficient_quota"):
            raise Problem("Сначала разберите причину приостановки.",409)
        # Compare instants from the same clock, including after process restart.
        peers=[p for p in db.execute("SELECT id,url,account,next_refresh FROM api_providers")
               if set(scopes(row)) & set(scopes(p))]
        if any(peer["next_refresh"] and peer["next_refresh"]>now.isoformat() for peer in peers):
            raise Problem("Действует пауза обновления каталога.",429)
        group="managed:"+sha256(row["account"].encode()).hexdigest()
        endpoint="endpoint:"+scopes(row)[1].removeprefix("host:")
        if router.pause_at(db,{"provider":group,"endpoint_group":endpoint},row["id"],now):
            raise Problem("Действует пауза аккаунта или адреса API.",429)
        pending=db.execute("SELECT count(*) FROM api_providers WHERE health='checking'").fetchone()[0]
        if pending>=2:
            raise Problem("Каталоги уже обновляются.",409)
        db.execute("UPDATE api_providers SET health='checking',next_refresh=? WHERE id=?",
                   ((now+timedelta(seconds=max(policy["catalog_interval"],25))).isoformat(),row["id"]))
    code="catalog_ready"
    delay=0
    models,conflicts,skipped={},set(),0
    try:
        job={"model":"catalog","config":{"url":row["url"],"managed":row["id"],
             "key_file":str(provider_secrets.location(academy,row["key_ref"]))},
             "timeout":min(15,policy["timeout"]),"cancel":network_stop,"catalog":True}
        response=providers.invoke(job)
        models,conflicts,skipped=parse_catalog(response)
        if skipped:
            code="catalog_partial" if models else "catalog_invalid_entries"
    except providers.Unavailable as exc:
        code=STATUSES.get(exc.status,"http_error")
        delay=exc.delay if exc.status in (429,503) else 0
    except (RuntimeError,Problem):
        code="catalog_invalid_or_unreachable"
    with changes(academy) as db:
        live=find(db,row["id"])
        if live["rev"]!=row["rev"]:
            return {"id":live["id"],"status":"stale_catalog","count":None}
        loaded=code in ("catalog_ready","catalog_partial")
        failures=0 if loaded else min(live["failures"]+1,8)
        next_at=academy.clock()+timedelta(seconds=max(delay,min(86400,policy["catalog_interval"]*2**failures)))
        db.execute("UPDATE api_providers SET health=?,checked=?,next_refresh=?,failures=? WHERE id=?",
                   (code,academy.clock().isoformat(),next_at.isoformat(),failures,live["id"]))
        if loaded:
            db.execute("INSERT INTO api_catalog_history(provider,at,inventory) VALUES(?,?,?)",
                       (live["id"],academy.clock().isoformat(),encode(models)))
            db.execute("""DELETE FROM api_catalog_history WHERE provider=? AND id NOT IN
                       (SELECT id FROM api_catalog_history WHERE provider=? ORDER BY id DESC LIMIT 16)""",(live["id"],live["id"]))
            for name,meta in models.items():
                put_model(db,academy,live["id"],name,meta,"present")
        elif code in BLOCKING:
            block(db,academy,live["id"],code)
        elif code in ("rate_limit","upstream_unavailable"):
            router.defer_provider(db,group,next_at)
            router.defer_provider(db,endpoint,next_at)
        if code == "catalog_ready" or conflicts:
            for old in db.execute("SELECT id,external,presence FROM api_models WHERE provider=? AND presence!='missing'",
                                  (live["id"],)).fetchall():
                name=old["external"]
                if name in conflicts or (code=="catalog_ready" and name not in models and old["presence"]=="present"):
                    db.execute("UPDATE api_models SET presence='missing',allowed=0 WHERE id=?",(old["id"],))
                    event(db,academy,live["id"],"catalog","model_conflict" if name in conflicts else "model_missing",old["id"])
        detail=f"Пропущено записей: {skipped}. Конфликтующих ID: {len(conflicts)}." if skipped else None
        event(db,academy,live["id"],"catalog",code,detail)
    return {"id":row["id"],"status":code,"count":len(models) if loaded else None,"skipped":skipped}


def models_edit(academy,req):
    enabled=req.get("allowed")
    if type(enabled) is not bool:
        raise Problem("Укажите разрешение для моделей.")
    ids=req.get("models")
    if (not isinstance(ids,list) or not 1<=len(ids)<=MAX_MODELS or
            any(not isinstance(model,str) or len(model)>80 for model in ids)):
        raise Problem("Выберите модели.")
    with changes(academy) as db:
        row=find(db,req.get("id"))
        for model in set(ids):
            if not db.execute("SELECT 1 FROM api_models WHERE id=? AND provider=?",(model,row["id"])).fetchone():
                raise Problem("Модель относится к другому поставщику.")
            db.execute("UPDATE api_models SET allowed=? WHERE id=?",(int(enabled),model))
        event(db,academy,row["id"],"models","allowed" if enabled else "disabled",str(len(set(ids))))
    return {"count":len(set(ids))}


def model_edit(academy,req):
    metadata=req.get("metadata",{})
    names={"kind","context","revision","input_usd_micro_per_million","output_usd_micro_per_million",
           "cost_rank","capacity_rank"}
    if not isinstance(metadata,dict) or set(metadata)-names:
        raise Problem("Некорректные поля модели.")
    for name,value in metadata.items():
        if value is None:
            continue
        if name=="kind":
            if value not in KINDS:
                raise Problem("Неизвестный тип модели.")
        elif name=="revision":
            string(value,100)
        else:
            low,high=(128,4000000) if name=="context" else (0,10000 if name.endswith("_rank") else 10**11)
            limit(value,low,high,name)
    with changes(academy) as db:
        row=find(db,req.get("id"))
        if running(db,row["id"]):
            raise Problem("Дождитесь завершения активного запроса.",409)
        alias=req.get("model")
        if alias is None:
            name=token(req.get("external"))
            alias="m_"+sha256((row["id"]+"\n"+name).encode()).hexdigest()[:28]
            if not db.execute("SELECT 1 FROM api_models WHERE id=?",(alias,)).fetchone():
                put_model(db,academy,row["id"],name,{"kind":"unknown","modalities":[]},"manual")
        original=db.execute("SELECT override,metadata FROM api_models WHERE id=? AND provider=?",(alias,row["id"])).fetchone()
        if not original:
            raise Problem("Модель не найдена.",404)
        before=json.loads(original["override"])
        final=dict(before)
        for key,value in metadata.items():
            if value is None:
                final.pop(key,None)
            else:
                final[key]=value
        db.execute("UPDATE api_models SET override=?,allowed=CASE WHEN ? THEN 0 ELSE allowed END WHERE id=?",
                   (encode(final),before.get("revision")!=final.get("revision"),alias))
        event(db,academy,row["id"],"models","metadata_saved",alias)
    return {"model":alias}


def reserve(db,academy,config,model,project,day,units,cost):
    row=find(db,config["managed"])
    require(db,model,config)
    month=day[:7]
    peers=[p for p in db.execute("SELECT id,url,account,settings FROM api_providers") if
           set(scopes(row)) & set(scopes(p))]
    for ids,name in (([row["id"]],"поставщика"),([p["id"] for p in peers],"аккаунта или адреса")):
        thresholds=[json.loads(p["settings"]) for p in peers if p["id"] in ids]
        sql_params=",".join("?" for _ in ids)
        for period in ("daily","monthly"):
            match=day if period=="daily" else month+"%"
            stats=db.execute(f"""SELECT count(*),coalesce(sum(max(u.reserved_tokens,r.units)),0),
                coalesce(sum(max(u.reserved_micro,r.cost_micro)),0)
                FROM api_usage u JOIN runs r ON r.id=u.run WHERE u.provider IN ({sql_params}) AND u.day LIKE ?""",
                (*ids,match)).fetchone()
            for suffix,total in zip(("calls","tokens","usd_micro"),(stats[0]+1,stats[1]+units,stats[2]+cost)):
                ceiling=min(item[f"{period}_{suffix}"] for item in thresholds)
                if total>ceiling:
                    raise Problem(f"Исчерпан бюджет {name}, {period}_{suffix}.",409)


def record(db,config,key,model,project,day,units,cost):
    id=config["managed"]
    row=find(db,id)
    db.execute("""INSERT INTO api_usage(run,provider,account,model,project,day,reserved_tokens,reserved_micro,billing)
                  VALUES(?,?,?,?,?,?,?,?,?)""",(key,id,row["account"],model,project,day,units,cost,config["billing"]))


class Stop:
    def __init__(self,academy,model,config,parent):
        self.academy,self.model,self.config,self.parent=academy,model,config,parent

    def is_set(self,db=None):
        if self.parent.is_set(db) if hasattr(self.parent,"with_db") or hasattr(self.parent,"task") else self.parent.is_set():
            return True
        if db is None:
            with closing(self.academy.connect()) as conn:
                return not usable(conn,self.model,self.config)
        return not usable(db,self.model,self.config)


def outcome(db,academy,config,key,status,http_status,reason,elapsed):
    if status=="stopped":
        code="stopped_unknown"
    elif status=="error":
        code=reason or STATUSES.get(http_status,"unknown_outcome")
    else:
        code="working" if status=="passed" else "response_checked_failed"
    db.execute("UPDATE api_usage SET outcome=?,elapsed=? WHERE run=?",(code,round(elapsed,4),key))
    if code in BLOCKING or code=="stopped_unknown":
        block(db,academy,config["managed"],"unknown_outcome" if code=="stopped_unknown" else code)
    if code!="working":
        event(db,academy,config["managed"],"generation",code)


def recover(db,academy):
    db.execute("UPDATE api_providers SET health='unknown' WHERE health='checking'")
    rows=db.execute("""SELECT u.run,u.provider FROM api_usage u JOIN runs r ON r.id=u.run WHERE r.status='interrupted' AND u.outcome IS NULL""").fetchall()
    for row in rows:
        db.execute("UPDATE api_usage SET outcome='unknown_outcome' WHERE run=?",(row["run"],))
        block(db,academy,row["provider"],"unknown_outcome")
        event(db,academy,row["provider"],"generation","unknown_outcome")


def legacy(db,academy):
    # Environment profiles are read-only and preserve their original alias and evidence.
    return [{"id":name,"label":c["model"],"url":c["url"],"enabled":c["enabled"],"read_only":True}
            for name,c in sorted(academy.legacy_config.items())]


def summary(academy):
    day=academy.clock().astimezone(academy.zone).date().isoformat()
    with closing(academy.connect()) as db:
        items=[]
        for row in db.execute("""SELECT p.id,p.label,p.url,p.preset,p.account,p.settings,p.enabled,p.rev,p.health,p.checked,p.next_refresh,p.blocked,
              p.key_ref IS NOT NULL has_key,
              (SELECT count(*) FROM api_models WHERE provider=p.id AND presence!='missing') detected,
              (SELECT count(*) FROM api_models WHERE provider=p.id AND allowed=1 AND presence!='missing') allowed,
              (SELECT count(DISTINCT u.model) FROM api_usage u WHERE u.provider=p.id AND u.outcome IN ('working','response_checked_failed')
                AND EXISTS (SELECT 1 FROM runs r JOIN api_models m ON m.id=u.model WHERE r.id=u.run
                  AND json_extract(r.environment,'$.revision')=coalesce(json_extract(m.override,'$.revision'),
                    json_extract(m.metadata,'$.revision'),'unpublished'))) tested
            FROM api_providers p ORDER BY p.created,p.id"""):
            item=dict(row)
            item["blocked"]=blocked(db,row)
            item["has_key"]=bool(item["has_key"] and provider_secrets.available(academy,find(db,row["id"])["key_ref"]))
            item["settings"]=json.loads(item["settings"])
            item["usage"]={}
            for period,prefix in (("day",day),("month",day[:7]+"%")):
                counters=db.execute("""SELECT count(*) calls,coalesce(sum(u.reserved_tokens),0) reserved_tokens,
                    coalesce(sum(u.reserved_micro),0) reserved_micro,
                    sum(CASE WHEN r.metering='reported' THEN r.units END) reported_tokens,
                    coalesce(sum(r.cost_micro),0) estimated_usd_micro,
                    coalesce(sum(r.status='running' OR u.outcome IN ('unknown_outcome','stopped_unknown','response_model_mismatch')),0) uncertain_calls
                    FROM api_usage u JOIN runs r ON r.id=u.run WHERE u.provider=? AND u.day LIKE ?""",(row["id"],prefix)).fetchone()
                item["usage"][period]=dict(counters)
                lim="daily" if period=="day" else "monthly"
                item["usage"][period]["remaining_calls"]=max(0,item["settings"][lim+"_calls"]-counters["calls"])
            items.append(item)
        return {"providers":items,"legacy":legacy(db,academy),
                "default":{"preset":"reformboss","label":"ИИШКО Gateway","url":PRESET},
                "farm":{"daily_usd_micro":academy.farm_money,"monthly_usd_micro":academy.farm_monthly}}


def catalog(academy,id):
    with academy.registry_lock, closing(academy.connect()) as db:
        row=find(db,id)
        result=[]
        for m in db.execute("SELECT * FROM api_models WHERE provider=? ORDER BY external",(id,)):
            latest=[dict(r) for r in db.execute("""SELECT u.outcome,u.elapsed,r.status,r.started,r.http_status,r.role,r.level,
                        r.module,r.skill_id,r.metering,r.units,r.cost_micro,r.mode,r.environment
                        FROM api_usage u JOIN runs r ON r.id=u.run WHERE u.model=? ORDER BY r.rowid DESC LIMIT 20""",(m["id"],))]
            from . import trials
            environment=trials.environment(academy,m["id"])
            residual=[{k:v for k,v in run.items() if k!="environment"} for run in latest]
            verified=[{k:r[k] for k in ("role","level","module","started")} for r in latest
                      if r["mode"]=="exam" and r["status"]=="passed" and json.loads(r["environment"])==environment]
            current=[r for r in latest if json.loads(r["environment"])==environment]
            ok=[r["elapsed"] for r in current if r["outcome"]=="working" and r["elapsed"] is not None]
            result.append({"id":m["id"],"external":m["external"],"provider":id,"account":row["account"],
                "catalog":json.loads(m["metadata"]),"operator":json.loads(m["override"]),"allowed":bool(m["allowed"]),
                "presence":m["presence"],"seen":m["seen"],"usable":academy.models[m["id"]]["enabled"] and usable(db,m["id"],academy.config[m["id"]]),
                "health":current[0]["outcome"] if current else "not_verified","avg_seconds":round(sum(ok)/len(ok),3) if ok else None,
                "successes_in_sample":len(ok),"verified":verified,"history":residual})
        return {"models":result,"diagnostics":[dict(r) for r in db.execute(
            "SELECT d.id,d.model,d.mode,d.created FROM api_diagnostics d JOIN api_models m ON m.id=d.model WHERE m.provider=? ORDER BY d.created DESC LIMIT 25",(id,))],
            "events":[dict(r) for r in db.execute(
            "SELECT at,action,code,detail FROM api_events WHERE provider=? ORDER BY id DESC LIMIT 40",(id,))]}


def diagnostic_prepare(academy,req):
    from . import trials
    depth=req.get("depth","quick")
    all_roles=("planner","developer","architect","clerk","examiner","quality","engineer","keeper","security","teacher")
    # Roles are the Academy's existing objective assessment tracks.
    from .curriculum import LESSONS
    roles=[r for r in all_roles if r in LESSONS]
    sizes={"quick":2,"standard":6,"deep":len(roles)}
    if depth not in sizes:
        raise Problem("Неизвестный режим диагностики.")
    model=req.get("model")
    if not isinstance(model,str):
        raise Problem("Выберите модель.")
    project=string(req.get("project","Диагностика API"),100)
    with academy.transaction() as db:
        cfg=academy.config.get(model,{})
        if not cfg.get("managed") or not academy.models[model]["enabled"] or "academy" not in cfg["scenarios"]:
            raise Problem("Разрешите модель и учебный сценарий.",409)
        require(db,model,cfg)
        id=uuid4().hex
        slots=[{"run":str(uuid4()),"role":r,"level":1 if depth!="deep" else 2} for r in roles[:sizes[depth]]]
        db.execute("INSERT INTO api_diagnostics VALUES(?,?,?,?,?,?,?)",
                   (id,model,encode(trials.environment(academy,model)),project,depth,encode(slots),academy.clock().isoformat()))
        event(db,academy,cfg["managed"],"diagnostics","prepared",id)
    return diagnostic_view(academy,id)


def diagnostic_view(academy,id):
    with closing(academy.connect()) as db:
        row=db.execute("SELECT * FROM api_diagnostics WHERE id=?",(id,)).fetchone()
        if not row:
            raise Problem("План диагностики не найден.",404)
        slots=json.loads(row["slots"])
        for slot in slots:
            match=db.execute("SELECT status,units,cost_micro FROM runs WHERE id=?",(slot["run"],)).fetchone()
            slot["result"]=dict(match) if match else None
        cfg=academy.config[row["model"]]
        output=min(academy.output,cfg["output"])
        cap=json.loads(row["environment"])["context"]
        # Conservative window-sized upper bound, since held-out cases stay unmaterialized.
        input_tokens=max(0,cap-output)
        upper=(input_tokens*cfg.get("input_usd_micro_per_million",0)+output*cfg.get("output_usd_micro_per_million",0)+999999)//1000000
        return {"id":id,"model":row["model"],"mode":row["mode"],"project":row["project"],
                "calls":len(slots),"max_tokens":len(slots)*cap,
                "estimated_max_usd_micro":upper*len(slots) if cfg["billing"]=="token" else None,
                "billing":cfg["billing"],"slots":slots}


def diagnostic_step(academy,req):
    id=req.get("id")
    pos=req.get("index")
    if not isinstance(id,str) or type(pos) is not int:
        raise Problem("Выберите диагностический шаг.")
    with closing(academy.connect()) as db:
        row=db.execute("SELECT * FROM api_diagnostics WHERE id=?",(id,)).fetchone()
        if not row:
            raise Problem("План диагностики не найден.",404)
        slots=json.loads(row["slots"])
        if not 0<=pos<len(slots):
            raise Problem("Диагностический шаг отсутствует.")
        slot=slots[pos]
        expected=row["environment"]
    return academy.run({"id":slot["run"],"mode":"diagnostic","role":slot["role"],"level":slot["level"],
                        "model":row["model"],"project":row["project"]},diagnostic=expected)
