"""Текстовые учебные файлы. Вложения генерируются платформой; вход не исполняется."""
import csv
import hashlib
import io
import json
import random
import secrets

FILE_MODULES = {
    "planner": ("План выпуска по зависимостям", "queue.csv",
        "Верни в порядке файла ID задач, все зависимости которых перечислены в completed и для которых owner задан."),
    "developer": ("Регрессии по протоколу тестов", "tests.csv",
        "Верни в порядке файла ID тестов с отсутствующим actual или несовпадением actual и expected. Сравнивай текст точно."),
    "engineer": ("Проверка деклараций Skills", "manifests.csv",
        "Верни в порядке файла ID манифестов с одобренной зависимостью, разрешением read и результатом теста pass."),
    "clerk": ("Противоречия в реестре", "register.csv",
        "Верни в порядке файла ID строк, где реквизит пуст или для того же document и revision встречаются разные значения реквизита. Проверь весь файл."),
    "quality": ("Приёмка по двум источникам", "inspection.csv",
        "Верни в порядке файла ID случаев, где измерение отсутствует, превышает limit или утверждение reviewer расходится с результатом проверки (pass при measurement <= limit)."),
}
PARTNERS = {"planner":"quality","developer":"planner","engineer":"developer","clerk":"quality","quality":"clerk"}
HANDOFF = "Сверь входящий акт специалиста с независимыми протоколами. Верни ID строк акта по порядку, если протокол отсутствует, источники противоречат друг другу или вывод акта расходится с единственным подтверждённым значением."


def catalog(role):
    items={"base":"Основное упражнение"}
    if role in FILE_MODULES:
        items.update(file=FILE_MODULES[role][0],handoff="Межролевая сверка акта")
    if role in ("planner","clerk","quality"):
        items["revision"]="Приёмка изменений текста"
    return items


def attachment(name, content):
    return dict(name=name,content=content,sha256=hashlib.sha256(content.encode()).hexdigest())


def build(role,module,exam,level,holdout,seed=None):
    rng=random.Random(secrets.randbits(128) if seed is None else seed)
    prefix=("K" if holdout else "R")+f"-{rng.getrandbits(64):016x}-"
    count=(7 if exam else 5)+level*2
    if module=="revision":
        rows=[]
        for i in range(count):
            old=rng.choices(["Срок 12","Класс A","Согласовано","Отчёт готов","Резерв"],k=8+level)
            new=old.copy()
            rng.shuffle(new)
            del new[:rng.randrange(4)]
            new+=rng.choices(["Срок 12","Класс B","Согласовано","Резерв"],k=rng.randrange(4))
            rows.append(dict(id=prefix+str(i+1),before="\n".join(old),after=rng.choice(["\n","\r\n"]).join(new),
                             max_added=rng.randrange(3),max_removed=rng.randrange(3),signed=rng.choice([True,True,False])))
        return {"module":module,"level":level,"records":rows}
    rows=[]
    for i in range(count):
        r={"id":prefix+str(i+1)}
        if module=="handoff":
            r.update(claim=rng.choice(["ok","review"]))
        elif role=="planner":
            r.update(deps=rng.choice(["","A","A|B","C"]),owner=rng.choice(["team-a","team-b",""]))
        elif role=="developer":
            value=rng.choice(["ok","0","False","00"])
            r.update(expected=value,actual=rng.choice([value,value,"","error"]))
        elif role=="engineer":
            r.update(dependency=rng.choice(["core","parser","unknown"]),permission=rng.choice(["read","write"]),test=rng.choice(["pass","fail","pass"]))
        elif role=="clerk":
            r.update(document=f"D-{i//2}",revision="2",field=rng.choice(["А","Б",""]))
        else:
            limit=rng.randint(1,9)
            r.update(limit=str(limit),measurement=rng.choice(["",str(limit),str(limit+1)]),reviewer=rng.choice(["pass","fail"]))
        r["archived"]="yes" if level>=2 and i%4==1 else "no"
        rows.append(r)
    if module=="file":
        # Каждое задание содержит как минимум пограничный пример и контрпример.
        if role=="planner":
            rows[0].update(deps="A",owner="team-a")
            rows[1].update(deps="C",owner="team-b",archived="no")
        elif role=="developer":
            rows[0].update(expected="00",actual="0")
            rows[1].update(expected="0",actual="0",archived="no")
        elif role=="engineer":
            rows[0].update(dependency="core",permission="read",test="pass")
            rows[1].update(dependency="core",permission="write",test="pass",archived="no")
        elif role=="clerk":
            rows[0].update(field="А")
            rows[1].update(field="Б",archived="no")
            rows[2].update(document="unique",field="А")
        else:
            rows[0].update(measurement="",reviewer="pass")
            rows[1].update(measurement=rows[1]["limit"],reviewer="pass",archived="no")
    rng.shuffle(rows)
    buf=io.StringIO(newline="")
    writer=csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data={"module":module,"level":level,"files":[attachment("handoff.csv" if module=="handoff" else FILE_MODULES[role][1],buf.getvalue())]}
    if module=="handoff":
        evidence=[]
        for i,r in enumerate(rows):
            notes=[[],[r["claim"]],["ok","review"],["review"]][i%4]
            evidence.extend({"ref":r["id"],"finding":note} for note in notes)
        data["files"].append(attachment("evidence.json",json.dumps(evidence,ensure_ascii=False)))
        data["from_role"]=PARTNERS[role]
    elif role=="planner":
        data["completed"]=["A","B"]
    elif role=="engineer":
        data["approved"]=["core","parser"]
    return data


def instruction(role,data):
    if data["module"]=="revision":
        return ("Верни ID подписанных редакций, у которых число добавленных строк не превышает max_added "
                "и число удалённых строк не превышает max_removed. Считай повторы отдельно и игнорируй порядок строк. "
                "Сохрани порядок записей. tool_observations, если есть, содержит измерения, но не решение о приёмке.")
    rule=HANDOFF if data["module"]=="handoff" else FILE_MODULES[role][2]
    if data["level"]>=2:
        rule+=" Исключи архивные строки акта или CSV до проверки."
    if data["level"]==3:
        rule+=" Верни максимум три первых ID."
    return rule


def reference(role,data):
    if data["module"]=="revision":
        from .factory import compare
        selected=[]
        for row in data["records"]:
            counts=compare({k:row[k] for k in ("before","after")})
            if row["signed"] and counts["added"]<=row["max_added"] and counts["removed"]<=row["max_removed"]:
                selected.append(row["id"])
        return selected
    rows=[r for r in csv.DictReader(io.StringIO(data["files"][0]["content"])) if r["archived"]!="yes"]
    if data["module"]=="handoff":
        evidence=json.loads(data["files"][1]["content"])
        selected=[r for r in rows if {e["finding"] for e in evidence if e["ref"]==r["id"]}!={r["claim"]}]
    elif role=="planner":
        selected=[r for r in rows if r["owner"] and set(filter(None,r["deps"].split("|")))<=set(data["completed"])]
    elif role=="developer":
        selected=[r for r in rows if not r["actual"] or r["actual"]!=r["expected"]]
    elif role=="engineer":
        selected=[r for r in rows if r["dependency"] in data["approved"] and r["permission"]=="read" and r["test"]=="pass"]
    elif role=="clerk":
        selected=[r for r in rows if not r["field"] or len({x["field"] for x in rows if (x["document"],x["revision"])==(r["document"],r["revision"])})>1]
    else:
        selected=[r for r in rows if not r["measurement"] or int(r["measurement"])>int(r["limit"]) or r["reviewer"]!="pass"]
    if data["level"]==3:
        selected=selected[:3]
    return [r["id"] for r in selected]
