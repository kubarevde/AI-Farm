"""Deterministic analysis contracts for a related set of DOCX documents."""
from datetime import date
from io import BytesIO
import hashlib
import json
import re
import shutil
from unicodedata import normalize
from zipfile import ZipFile, ZIP_STORED

from . import docx_edits
from .management import Problem, string
from .storage import CHUNK, MIB
from .workspace_formats import FILE_LIMIT, name_of, unpack

MAX_DOCS=80
INDEX_LIMIT=3*MIB
CONTEXT_LIMIT=4096


def configure(request):
    fields=request.get("fields")
    if not isinstance(fields,list) or not 1<=len(fields)<=16:
        raise Problem("Добавьте от 1 до 16 полей схемы.")
    normalized=[]
    for field in fields:
        if not isinstance(field,dict) or set(field)-{"key","label","type"}:
            raise Problem("Некорректное поле схемы.")
        key=field.get("key")
        kind=field.get("type","text")
        if not isinstance(key,str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}",key) or kind not in ("text","integer","date"):
            raise Problem("Проверьте ключ и тип поля.")
        label=string(field.get("label"),60)
        if ":" in label or any(ord(c)<32 for c in label):
            raise Problem("Метка поля должна быть однострочной.")
        normalized.append({"key":key,"type":kind,"label":label})
    if len({f["key"] for f in normalized})!=len(fields) or len({f["label"].casefold() for f in normalized})!=len(fields):
        raise Problem("Ключи и метки схемы должны быть уникальны.")

    def names(key):
        value=request.get(key,[])
        if not isinstance(value,list) or len(value)>MAX_DOCS:
            raise Problem("Некорректный список документов.")
        paths=[name_of(n) for n in value]
        if len(set(paths))!=len(paths):
            raise Problem("Документы в одном списке должны быть уникальны.")
        return paths

    marker=request.get("missing_marker")
    if marker is not None:
        marker=string(marker,60)
        if any(ord(c)<32 for c in marker):
            raise Problem("Маркер пустого значения должен быть однострочным.")
    manual=request.get("edits",[])
    if not isinstance(manual,list) or len(manual)>32:
        raise Problem("До 32 документов с операторскими правками.")
    for item in manual:
        if (not isinstance(item,dict) or set(item)!={"name","sha256","changes"}
                or not isinstance(item["sha256"],str) or not re.fullmatch(r"[a-f0-9]{64}",item["sha256"])):
            raise Problem("Для операторской правки нужны имя, SHA-256 и список изменений.")
        name_of(item["name"])
        docx_edits.group_edits(item["changes"],100000)
    if len({item["name"] for item in manual})!=len(manual):
        raise Problem("Объедините правки одного документа.")
    return {"fields":normalized,"authority":names("authority"),"exclude":names("exclude"),
            "missing_marker":marker,"edits":manual}


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def ref(record):
    return {k:record[k] for k in ("id","name","version","sha256","size")}


def registry(records):
    return {"documents":[ref(record) for record,_ in records]}


def make_index(records, *, adjusted=None, replacements=None):
    rows=[]
    logical_bytes=2
    for record,stream in records:
        if record["size"]>FILE_LIMIT:
            raise Problem("DOCX превышает предел обработки 1 МиБ.",413)
        content=stream.read(FILE_LIMIT+1)
        if adjusted and record["name"] in adjusted:
            content=adjusted[record["name"]]
        info=docx_edits.index(content)
        source=ref(record)
        if adjusted and record["name"] in adjusted:
            source=ref(replacements[record["name"]])
        row=dict(info,source=source)
        logical_bytes+=len(encode(row))+1
        if logical_bytes>INDEX_LIMIT:
            raise Problem("Индекс комплекта превышает лимит.",413)
        rows.append(row)
    serialized=encode({"documents":rows})
    if len(serialized)>INDEX_LIMIT:
        raise Problem("Индекс комплекта превышает лимит.",413)
    return rows,serialized


def value_of(value,kind):
    text=normalize("NFC"," ".join(value.split()))
    if kind=="integer":
        if not re.fullmatch(r"[+-]?[0-9]{1,14}",text):
            return None
        return str(int(text))
    if kind=="date":
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return None
    return text.casefold() or None


def extract(documents,config):
    facts=[]
    labels={x["label"].casefold():x for x in config["fields"]}
    for doc in documents:
        cells={}
        for fragment in doc["fragments"]:
            if fragment["offset"]==0 and "cell" in fragment and fragment["text"].strip():
                key=(fragment["table"],fragment["row"],fragment["cell"])
                cells.setdefault(key,[]).append(fragment)
        for fragment in doc["fragments"]:
            if fragment["offset"]!=0:
                continue
            label,separator,tail=fragment["text"].partition(":")
            field=labels.get(label.strip().casefold())
            if not field:
                continue
            if separator:
                value=tail.strip()
                offset=len(label)+1+len(tail)-len(tail.lstrip())
            elif "cell" in fragment:
                adjacent=cells.get((fragment["table"],fragment["row"],fragment["cell"]+1),[])
                if len(adjacent)!=1:
                    continue
                fragment=adjacent[0]
                value=fragment["text"].strip()
                offset=len(fragment["text"])-len(fragment["text"].lstrip())
            else:
                continue
            if len(facts)>=3500 or len(value)>500:
                raise Problem("Слишком много сведений или значение поля слишком длинное.",413)
            source=dict(doc["source"],paragraph=fragment["paragraph"],offset=offset)
            source.update({k:fragment[k] for k in ("table","row","cell") if k in fragment})
            missing=not value or value==config["missing_marker"]
            facts.append({"field":field["key"],"value":value,
                          "normalized":None if missing else value_of(value,field["type"]),
                          "missing":missing,"source":source})
    return facts


def reconcile(docs,facts,config,*,recommend=True):
    names=[document["name"] for document in docs]
    priorities=config["authority"]
    if set(priorities+config["exclude"])-set(names):
        raise Problem("Схема ссылается на отсутствующий документ.",409)
    by={}
    for fact in facts:
        by.setdefault((fact["field"],fact["source"]["name"]),[]).append(fact)
    problems=[]
    changes={}
    counts={key:0 for key in ("confirmed","conflict","missing","ambiguous","duplicate")}
    for field in config["fields"]:
        key=field["key"]
        rows={name:by.get((key,name),[]) for name in names}
        selected=None
        for name in priorities:
            all_rows=rows[name]
            candidates={f["normalized"] for f in all_rows if f["normalized"] is not None}
            if candidates:
                if len(candidates)==1 and all(f["normalized"] is not None for f in all_rows):
                    selected=all_rows[0]
                break
            if any(not fact["missing"] for fact in all_rows):
                break
        global_values={f["normalized"] for hits in rows.values() for f in hits if f["normalized"] is not None}
        contributing=sum(any(f["normalized"] is not None for f in hit) for hit in rows.values())
        for name,hit in rows.items():
            present={f["normalized"] for f in hit if f["normalized"] is not None}
            comparison=selected and selected["normalized"]
            if len(present)>1 or any(f["normalized"] is None and not f["missing"] for f in hit):
                status="ambiguous"
            elif not present:
                status="missing"
            elif comparison is not None and comparison not in present or comparison is None and len(global_values)>1:
                status="conflict"
            else:
                status="duplicate" if len(hit)>1 else "confirmed" if contributing>1 and (comparison is not None or len(global_values)==1) else None
            if status:
                counts[status]+=1
            if status and status!="confirmed":
                problems.append({"field":key,"document":name,"status":status,"facts":hit,
                                 "authority":selected,"operator_required":status in ("missing","ambiguous","conflict")})
            if not recommend or name in config["exclude"] or len(hit)!=1:
                continue
            fact=hit[0]
            replacement=None
            mark=None
            if status=="conflict" and selected:
                replacement,mark=selected["value"],"yellow"
            elif status=="missing" and fact["value"]=="" and config["missing_marker"]:
                replacement,mark=config["missing_marker"],"red"
            if replacement is not None and replacement!=fact["value"]:
                source=fact["source"]
                changes.setdefault(name,{"source":source,"edits":[]})["edits"].append({
                    "paragraph":source["paragraph"],"start":source["offset"],"before":fact["value"],
                    "after":replacement,"mark":mark})
    if recommend:
        by_name={item["name"]:item for item in docs}
        for item in config["edits"]:
            origin=by_name.get(item["name"])
            if origin is None or origin["sha256"]!=item["sha256"] or item["name"] in config["exclude"]:
                raise Problem("Операторская правка ссылается на отсутствующую, исключённую или устаревшую версию.",409)
            group=changes.setdefault(item["name"],{"source":origin,"edits":[]})
            group["edits"]+=item["changes"]
            docx_edits.group_edits(group["edits"],100000)
    return {"counts":counts,"issues":problems,"changes":[changes[name] for name in sorted(changes)]}


def fragments(index,query,limit=CONTEXT_LIMIT):
    tokens=set(re.findall(r"[^\W_]+",query.casefold()))
    if not tokens:
        return []
    ranked=[]
    for document in index["documents"]:
        for row in document["fragments"]:
            words=set(re.findall(r"[^\W_]+",row["text"].casefold()))
            score=len(tokens & words)
            if score:
                ranked.append((score,document["source"],row))
    ranked.sort(key=lambda hit:(-hit[0],hit[1]["name"],hit[2]["paragraph"],hit[2]["offset"]))
    selected=[]
    for score,source,row in ranked:
        value={"source":source,"fragment":dict(row,text=row["text"][:500]),"score":score}
        if len(encode([*selected,value]))<=limit:
            selected.append(value)
        if len(selected)==8:
            break
    return selected


def report_bytes(value):
    content=encode(value)
    if len(content)>INDEX_LIMIT:
        raise Problem("Аналитический отчёт превышает предел.",413)
    return content


def artifact(records,name):
    for record,stream in records:
        if record["name"]==name:
            if record["size"]>INDEX_LIMIT:
                raise Problem("Промежуточный отчёт превышает предел.",413)
            return json.loads(stream.read(INDEX_LIMIT+1))
    raise Problem("Обязательный результат этапа отсутствует.",409)


def pinned(source,documents):
    actual={r["name"]:r for r,_ in documents}
    for group in source:
        origin=group["source"]
        r=actual.get(origin["name"])
        if r is None or any(r[k]!=origin[k] for k in ("id","version","sha256")):
            raise Problem("Утверждённая правка ссылается на устаревшую версию.",409)


def read_documents(records):
    if sum(r["size"] for r,_ in records)>8*MIB:
        raise Problem("Исправленные документы превышают предел проверки.",413)
    return {r["name"]:stream.read(r["size"]+1) for r,stream in records}


def archive(spool,objects):
    hashes={}
    with ZipFile(spool,"w",ZIP_STORED) as target:
        for name,(expected,stream) in sorted(objects.items()):
            stream.seek(0)
            with target.open(name_of(name),"w") as entry:
                shutil.copyfileobj(stream,entry,length=CHUNK)
            hashes[name]=expected
    size=spool.tell()
    spool.seek(0)
    with ZipFile(spool) as target:
        if sorted(target.namelist())!=sorted(hashes):
            raise Problem("Неверный состав итогового ZIP.",409)
        for name,digest in hashes.items():
            with target.open(name) as member:
                if hashlib.file_digest(member,"sha256").hexdigest()!=digest:
                    raise Problem("Итоговый ZIP изменяет файл.",409)
    spool.seek(0)
    return {"files":len(hashes),"size":size,"sha256":hashlib.file_digest(spool,"sha256").hexdigest()}


def execute(stage,job,source,working,reports,spool):
    if stage=="unpack":
        if source[0][0]["size"]>FILE_LIMIT:
            raise Problem("Входной ZIP превышает предел обработки 1 МиБ.",413)
        docs=unpack(source[0][1].read(FILE_LIMIT+1))
        if not 1<=len(docs)<=MAX_DOCS or any(not name.casefold().endswith(".docx") or len(value)>FILE_LIMIT
                                           for name,value in docs.items()):
            raise Problem("Поддерживается ZIP из 1–80 DOCX, до 1 МиБ на документ.",413)
        for name in docs:
            name_of("documents/"+name)
        return {"documents":len(docs)},docs,"bundle_original"
    if stage=="registry":
        report=registry(source)
        return {"documents":len(source)},{"registry.json":encode(report)},"bundle_registry"
    if stage=="index":
        rows,content=make_index(source)
        return {"documents":len(rows),"paragraphs":sum(d["paragraphs"] for d in rows),
                "explicit_pages":sum(d["explicit_pages"] for d in rows),
                "index_bytes":len(content)},{"index.json":content},"bundle_index"
    config=job["config"]
    if stage=="extract":
        index=artifact(reports,"index.json")
        facts=extract(index["documents"],config)
        return {"facts":len(facts)},{"facts.json":report_bytes(facts)},"bundle_facts"
    if stage=="reconcile":
        docs=artifact(reports,"registry.json")["documents"]
        facts=artifact(reports,"facts.json")
        proposal=reconcile(docs,facts,config)
        return {"counts":proposal["counts"],"documents_to_edit":len(proposal["changes"])},{
            "proposal.json":report_bytes(proposal)},"bundle_proposal"
    if stage=="edit":
        proposal=artifact(reports,"proposal.json")
        edits=proposal["changes"]
        pinned(edits,source)
        changes={g["source"]["name"]:g["edits"] for g in edits}
        generated={}
        total=0
        for r,stream in source:
            name=r["name"]
            if name in changes:
                result=docx_edits.edit(stream.read(FILE_LIMIT+1),changes[name])
                total+=len(result)
                if total>8*MIB:
                    raise Problem("Исправленные документы превышают предел этапа.",413)
                generated[name]=result
        return {"modified":len(generated),"edits":sum(map(len,changes.values()))},generated,"working"
    if stage=="verify":
        proposal=artifact(reports,"proposal.json")
        changes=proposal["changes"]
        pinned(changes,source)
        expected={g["source"]["name"]:g["edits"] for g in changes}
        updated=read_documents(working)
        if set(updated)!=set(expected):
            raise Problem("Набор исправленных документов не соответствует утверждению.",409)
        checks=[]
        for r,stream in source:
            name=r["name"]
            if name in updated:
                count=docx_edits.verify(stream.read(FILE_LIMIT+1),updated[name],expected[name])
                checks.append({"source":ref(r),"result_sha256":hashlib.sha256(updated[name]).hexdigest(),**count})
                stream.seek(0)
        final,_=make_index(source,adjusted=updated,replacements={r["name"]:r for r,f in working})
        reviewed=reconcile([d["source"] for d in final],extract(final,config),config,recommend=False)
        old={(i["field"],i["document"],i["status"]) for i in proposal["issues"]}
        new={(i["field"],i["document"],i["status"]) for i in reviewed["issues"]}
        if new-old:
            raise Problem("Итоговая сверка обнаружила новые расхождения.",409)
        report={"passed":True,"version":job["version"],"requirements":job["requirements"],"documents":len(source),
                "approved_changes":changes,"checked":checks,"before":proposal["counts"],"after":reviewed["counts"],
                "unresolved":sum(reviewed["counts"][k] for k in ("missing","conflict","ambiguous")),
                "professional_review":"operator"}
        return {k:report[k] for k in ("passed","documents","before","after","unresolved","professional_review")},{
            "verification.json":report_bytes(report)},"report"
    if stage=="export":
        docs={r["name"]:(r["sha256"],f) for r,f in source}
        docs.update({r["name"]:(r["sha256"],f) for r,f in working})
        members={"documents/"+name:item for name,item in docs.items()}
        members.update({r["name"]:(r["sha256"],f) for r,f in reports})
        accepted=encode(job["professional"])
        members["acceptance.json"]=(hashlib.sha256(accepted).hexdigest(),BytesIO(accepted))
        if not {"registry.json","proposal.json","verification.json"}<=members.keys():
            raise Problem("В комплекте отсутствует обязательный отчёт.",409)
        return archive(spool,members),None,"archive"
    raise Problem("Неизвестный этап комплекта.")
