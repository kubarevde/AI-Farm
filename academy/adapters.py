"""Описания профилей и кодеки двух локальных HTTP-протоколов."""
import math

ROLES=("teacher","student","executor","examiner","critic","orchestrator")
PROMPT_VERSION="academy-json/3"


def configure(c):
    c.setdefault("protocol","openai")
    c["pinned"]="revision" in c
    c.setdefault("revision",c["model"])
    c.setdefault("model_roles",list(ROLES))
    c.setdefault("generation",{})
    c.setdefault("evidence","model")
    if c["protocol"] not in ("ollama","openai") or c["evidence"] not in ("model","fixture"):
        raise ValueError("Неизвестный протокол или источник измерений.")
    if not isinstance(c["revision"],str) or not c["revision"].strip():
        raise ValueError("Требуется версия модели.")
    if not isinstance(c["model_roles"],list) or not c["model_roles"] or any(r not in ROLES for r in c["model_roles"]):
        raise ValueError("Некорректные роли модели.")
    for key,low,high in (("context",128,4000000),("cost_rank",0,10000),("capacity_rank",0,10000)):
        if key in c and (type(c[key]) is not int or not low<=c[key]<=high):
            raise ValueError("Проверьте "+key)
    g=c["generation"]
    if not isinstance(g,dict) or set(g)-{"temperature","top_p","seed"}:
        raise ValueError("Поддерживаются temperature, top_p и seed.")
    for key,maximum in (("temperature",2),("top_p",1)):
        if key in g and (type(g[key]) not in (float,int) or not math.isfinite(g[key]) or not 0<=g[key]<=maximum):
            raise ValueError("Проверьте "+key)
    if "seed" in g and (type(g["seed"]) is not int or not 0<=g["seed"]<2**31):
        raise ValueError("Некорректный seed.")


def encode(c,messages,limit):
    model=c["model"]
    generation=c["generation"]
    if c["protocol"]=="ollama":
        options=dict(generation,num_predict=limit)
        if "context" in c:
            options["num_ctx"]=c["context"]
        return "/api/chat",dict(model=model,messages=messages,options=options,stream=False,format="json")
    return "/chat/completions",dict(model=model,messages=messages,max_tokens=limit,**generation)


def decode(protocol,packet):
    if protocol=="ollama":
        counts=[packet.get("prompt_eval_count"),packet.get("eval_count")]
        units=sum(counts) if all(type(x) is int and x>=0 for x in counts) else None
        return packet["message"]["content"],units
    return packet["choices"][0]["message"]["content"],(packet.get("usage") or {}).get("total_tokens")

DUTIES={
    "teacher":"Сформулируй воспроизводимую методику для ученика.",
    "student":"Примени выданную методику и проверь каждое исключение.",
    "executor":"Выполни задание с доступными инструкциями.",
    "examiner":"Независимо разбери задание согласно его критериям.",
    "critic":"Проверь неоднозначности и возможные противоречия перед ответом.",
    "orchestrator":"Определи порядок проверок перед итоговым отбором.",
}
