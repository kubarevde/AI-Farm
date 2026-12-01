"""Atomic model concurrency admission. The existing run transaction owns every lease."""
from urllib.parse import urlsplit
from hashlib import sha256
import json
from os.path import normpath

from .management import Problem


DIMENSIONS=("provider","account","model")


def configure(profile):
    limits=profile.setdefault("parallel",{})
    if (not isinstance(limits,dict) or set(limits)-set(DIMENSIONS) or
            any(type(n) is not int or not 1<=n<=8 for n in limits.values())):
        raise ValueError("parallel поддерживает provider, account, model от 1 до 8.")


def buckets(profile):
    address=profile.get("url")
    if not address:
        return ("simulator","simulator","simulator")
    host=urlsplit(address).hostname.casefold().rstrip(".")
    return host,profile["provider"],host+"\n"+profile["model"]


def credential_scope(profile):
    key=profile.get("key_file")
    return "credential:"+sha256(normpath(key).encode()).hexdigest() if key else None


def require(db,academy,mode,model,task=None,node=None):
    rows=db.execute("""SELECT r.model,r.mode,t.task,t.lineage FROM runs r LEFT JOIN model_leases t ON t.run=r.id
                       WHERE r.status='running'""").fetchall()
    if mode!="dynamic":
        if rows:
            raise Problem("Другое занятие ещё выполняется.",409)
        return
    if len(rows)>=academy.parallel or any(r["mode"]!="dynamic" for r in rows):
        raise Problem("Достигнут предел параллельности установки.",409)
    profile=academy.config.get(model,{})
    target=buckets(profile)
    if model!="simulator":
        aliases=[p for p in academy.config.values() if p["enabled"]]
        credential=credential_scope(profile)
        for i,dimension in enumerate(DIMENSIONS):
            def matches(p):
                return buckets(p)[i]==target[i] or i==1 and credential is not None and credential_scope(p)==credential
            cap=min(p["parallel"].get(dimension,1) for p in aliases if matches(p))
            if sum(matches(academy.config.get(r["model"],{})) for r in rows)>=cap:
                raise Problem("Достигнут предел параллельности профиля: "+dimension,409)
    local=[json.loads(r["lineage"]) for r in rows if r["task"]==task["id"]]
    if len(local)>=task["spec"]["max_parallel"]:
        raise Problem("Достигнут предел параллельности поручения.",409)
    for group in node["lineage"]:
        if sum(group in lineage for lineage in local)>=node["group_caps"].get(group,task["spec"]["max_parallel"]):
            raise Problem("Достигнут предел параллельности команды.",409)
