"""Closed typed graph format. Model proposals cannot supply executables or permissions."""
import re

from .curriculum import LESSONS
from .management import Problem, string

OPS={
    "brief":(None,"evidence"),
    "read":("source","evidence"),
    "inventory":("source","catalog"),
    "checksum":("source","digest"),
    "search_docx":("source","evidence"),
    "infer":("evidence","claim"),
    "verify":("claim","check"),
    "compare":("claim","check"),
    "collect":(None,"report"),
}
ID=re.compile(r"[a-z][a-z0-9_-]{0,29}")


def identifier(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise Problem("Некорректный идентификатор графа.")
    return value


def compile_graph(proposal,sources,spec):
    if not isinstance(proposal,dict) or set(proposal)!={"nodes","groups"}:
        raise Problem("Граф должен содержать nodes и groups.")
    groups=proposal["groups"]
    if not isinstance(groups,list) or len(groups)>7:
        raise Problem("Допускается до семи подкоманд.")
    parents={"main":None}
    caps={}
    for group in groups:
        if not isinstance(group,dict) or set(group)-{"id","parent","parallel"}:
            raise Problem("Некорректная подкоманда.")
        key,parent=identifier(group.get("id")),identifier(group.get("parent"))
        cap=group.get("parallel",spec["max_parallel"])
        if key in parents or type(cap) is not int or not 1<=cap<=spec["max_parallel"]:
            raise Problem("Некорректная квота или повтор подкоманды.")
        parents[key]=parent
        caps[key]=cap
    lineages={}
    for group in parents:
        path=[]
        key=group
        while key is not None:
            if key not in parents or key in path or len(path)>=spec["max_depth"]+1:
                raise Problem("Подкоманда создаёт цикл или превышает глубину.")
            path.append(key)
            key=parents[key]
        lineages[group]=path
    raw=proposal["nodes"]
    if not isinstance(raw,list) or not 2<=len(raw)<=12:
        raise Problem("Допускается от 2 до 12 этапов.")
    out={}
    for orig in raw:
        if not isinstance(orig,dict) or set(orig)-{"id","op","role","group","inputs","needs","condition","instruction"}:
            raise Problem("Некорректный этап или лишние параметры.")
        key=identifier(orig.get("id"))
        op=orig.get("op")
        if key in out or key=="propose" or not isinstance(op,str) or op not in OPS:
            raise Problem("Повтор этапа или незарегистрированная операция.")
        role=orig.get("role","developer")
        group=orig.get("group","main")
        if not isinstance(role,str) or role not in LESSONS or not isinstance(group,str) or group not in parents:
            raise Problem("Неизвестная роль или команда.")
        inputs,needs=orig.get("inputs",[]),orig.get("needs",[])
        if not isinstance(inputs,list) or len(inputs)>4 or not isinstance(needs,list) or len(needs)>11:
            raise Problem("Некорректные зависимости.")
        for need in needs:
            identifier(need)
        condition=orig.get("condition")
        if condition is not None:
            if (not isinstance(condition,dict) or set(condition)!={"node","passed"}
                    or type(condition["passed"]) is not bool):
                raise Problem("Некорректное условие этапа.")
            identifier(condition["node"])
        instruction=orig.get("instruction")
        if instruction is not None:
            instruction=string(instruction,600)
        if op in ("infer","search_docx","verify") and not instruction:
            raise Problem("Для этапа нужна инструкция или проверяемое значение.")
        out[key]={"id":key,"kind":"dynamic_infer" if op=="infer" else "dynamic_local","op":op,
                  "role":role,"job":instruction or op,"instruction":instruction,"group":group,"lineage":lineages[group],
                  "group_caps":caps,"inputs":inputs,"needs":needs,"condition":condition,"part":None,"output":OPS[op][1]}

    terminal=[n for n in out.values() if n["op"]=="collect"]
    if len(terminal)!=1 or terminal[0]["condition"] is not None:
        raise Problem("Требуется единственный безусловный этап collect.")
    final=terminal[0]
    if final["inputs"] or final["needs"]:
        raise Problem("Этап collect автоматически собирает результаты всех ветвей.")
    final["needs"]=[k for k in out if k!=final["id"]]
    if sum(n["op"]=="infer" for n in out.values())>spec["max_calls"]:
        raise Problem("План превышает бюджет вызовов.")
    if not any(n["op"] in ("verify","compare") and n["condition"] is None for n in out.values()):
        raise Problem("План должен содержать безусловную независимую проверку.")

    for node in out.values():
        op=node["op"]
        expected=OPS[op][0]
        if len(node["inputs"]) not in ({1,2,3,4} if op=="infer" else {2} if op=="compare" else {0} if op in ("collect","brief") else {1}):
            raise Problem("Число входов этапа не соответствует контракту.")
        for item in node["inputs"]:
            if expected=="source":
                if type(item) is not int or item not in sources:
                    raise Problem("Файл вне области рабочего пространства.")
                continue
            key=identifier(item)
            dependency=out.get(key)
            if (not dependency or dependency["output"]!=expected or dependency["condition"] is not None):
                raise Problem("Несовместимый тип или условный результат на входе.")
            if op in ("verify","compare") and node["role"]==dependency["role"]:
                raise Problem("Исполнитель и проверяющий должны иметь разные роли.")
            node["needs"].append(key)
        if op=="compare":
            names=node["inputs"]
            left,right=(out[k] for k in names)
            if names[0]==names[1] or left["inputs"]!=right["inputs"] or set(names)&set(left["needs"]+right["needs"]):
                raise Problem("Совет требует две слепые альтернативы с общим набором материалов.")
        if node["condition"]:
            target=out.get(node["condition"]["node"])
            if not target or target["output"]!="check" or target["condition"] is not None:
                raise Problem("Условие должно ссылаться на безусловную проверку.")
            node["needs"].append(target["id"])
        node["needs"]=list(dict.fromkeys(node["needs"]))
        if any(need not in out for need in node["needs"]):
            raise Problem("Зависимость отсутствует.")
        if not node["needs"]:
            node["needs"]=["propose"]

    ordered=[]
    seen={"propose"}
    while len(ordered)<len(out):
        ready=[n for n in out.values() if n["id"] not in seen and set(n["needs"])<=seen]
        if not ready:
            raise Problem("Граф содержит цикл.")
        for node in ready:
            ordered.append(node)
            seen.add(node["id"])
    return ordered
