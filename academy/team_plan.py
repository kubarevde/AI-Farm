"""Compile bounded team plans from supported task families."""
from .curriculum import LESSONS
from .management import Problem


def compile_plan(strategy,role,module):
    def node(key,kind,agent,job,needs=(),part=None,group="main"):
        return dict(id=key,kind=kind,role=agent,specialty=LESSONS[agent][1],job=job,
                    needs=list(needs),part=part,group=group)
    if strategy=="workspace" and module=="dynamic":
        from .orchestration import initial
        return [initial()]
    if strategy=="workspace" and module=="bundle":
        from .bundle_control import CONTRACTS
        roles={"unpack":"developer","registry":"keeper","index":"developer","extract":"planner",
               "reconcile":"quality","review":"architect","edit":"developer","verify":"examiner","accept":"quality","export":"keeper"}
        labels={"unpack":"Безопасно распаковать ZIP","registry":"Составить реестр","index":"Индексировать документы",
                "extract":"Извлечь сведения","reconcile":"Сверить и предложить правки","review":"Утвердить правки",
                "edit":"Внести адресные правки DOCX","verify":"Независимо проверить комплект","accept":"Зафиксировать профессиональное решение","export":"Проверить и собрать ZIP"}
        return [node("propose","bundle_config","architect","Настроить схему и критерии"),*[
            node(key,"bundle_"+key,roles[key],labels[key],needs,group="engineering" if key=="edit" else "main")
            | {"inputs":list(inputs),"output":output} for key,(needs,inputs,output) in CONTRACTS.items()]]
    if strategy=="workspace":
        return [
            node("propose","workspace_plan","architect","Подготовить предложение"),
            node("analyze","workspace_analyze","architect","Проанализировать исходники",["propose"]),
            node("apply","workspace_apply","developer","Применить зарегистрированный инструмент",["analyze"],group="engineering"),
            node("verify","workspace_verify","examiner","Независимо проверить результат",["apply"]),
            node("export","workspace_export","keeper","Подготовить ZIP и отчёт",["verify"]),
        ]
    if strategy=="selfdev":
        return [
            node("plan","architecture","architect","Закрепить цель и снимок"),
            node("patch","design","developer","Предложить замену функции",["plan"],group="engineering"),
            node("security","security","security","Проверить разрешённый синтаксис",["patch"],group="engineering"),
            node("test","test","quality","Сравнить копии в изолированной среде",["security"],group="engineering"),
            node("audit","audit","examiner","Сверить независимый отчёт с кандидатом",["test"]),
            node("memory","memory","keeper","Решение оператора и регистрация опыта",["audit"]),
        ]
    if strategy=="direct":
        drafts=[node("answer","solve",role,"Подготовить проверяемый результат")]
    elif strategy=="council":
        drafts=[
            node("answer-a","solve",role,"Независимое решение A",group="alternatives"),
            node("answer-b","solve",role,"Независимое решение B",group="alternatives"),
        ]
    elif strategy in ("sequence","parallel"):
        if module!="revision":
            raise Problem("Разбиение проверено только для независимых редакций текста.")
        drafts=[
            node("first","solve",role,"Проверить первую часть",part=0,group="review"),
            node("second","solve",role,"Проверить вторую часть",["first"] if strategy=="sequence" else [],
                 part=1,group="review"),
        ]
    else:
        raise Problem("Неизвестная стратегия.")
    if len(drafts)>1:
        drafts.append(node("compare","compare","quality","Сверить результаты с эталоном и синтезировать",
                           [n["id"] for n in drafts]))
    drafts.append(node("verify","verify","examiner","Независимая проверка итогового ответа",[drafts[-1]["id"]]))
    return drafts
