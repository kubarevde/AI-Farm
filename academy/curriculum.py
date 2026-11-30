"""Учебные наборы. Эталон вычисляется локально и не попадает в запрос модели."""
import random
import secrets
from . import modules

LESSONS = {
    "planner": ("Главный оркестратор", "Планирование", "Очередь задач", "Верни ID задач без незакрытых зависимостей по убыванию приоритета."),
    "developer": ("Программист", "Разработка", "Проверка контракта", "Верни ID записей, в которых count не является целым числом от 1 до 10 включительно. Логические значения недопустимы. Сохрани порядок входа."),
    "teacher": ("Методист учебного центра", "Проектирование занятий", "Отбор упражнений", "Верни ID упражнений, для которых выполнены все предпосылки и уровень равен целевому. Сохрани порядок входа."),
    "examiner": ("Экзаменатор", "Оценка результатов", "Сверка ответов", "Верни ID ответов, которые точно совпали с эталоном по всем полям. Сохрани порядок входа."),
    "keeper": ("Хранитель знаний", "Долговременная память", "Очистка каталога", "Для каждой темы выбери ID записи с максимальной версией. Упорядочь результат по алфавиту тем."),
    "engineer": ("Инженер навыков", "Версионирование", "Отбор релизов", "Верни ID навыков, у которых все проверки пройдены, список проверок не пуст и есть рецензия. Сохрани порядок входа."),
}


# Поля и пороги синтетических карточек заданы в каталоге упражнений.
SCREENING = {
    "architect": ("Архитектор программных систем", "Архитектурные решения", "Отбор конфигураций", "latency_ms", 80, "compatible"),
    "researcher": ("Исследователь", "Оценка источников", "Отбор наблюдений", "uncertainty_pct", 10, "reproduced"),
    "security": ("Специалист по информационной безопасности", "Защита данных", "Проверка резервных копий", "age_days", 7, "restore_tested"),
    "lawyer": ("Юрист", "Работа с реестром", "Отбор редакций по учебным метаданным", "revision_age", 30, "in_force"),
    "clerk": ("Документовед", "Документооборот", "Сверка карточек документов", "missing_fields", 0, "signed"),
    "quality": ("Независимый контролёр качества", "Контроль качества", "Приёмка результата", "open_defects", 0, "reviewed"),
}
for key,(name,focus,title,field,threshold,flag) in SCREENING.items():
    LESSONS[key] = (name,focus,title,f"Верни ID записей, где {field} ≤ {threshold} и {flag} равно true. Сохрани порядок входа.")


def exercise(role, exam, seed=None, level=1, holdout=False, module="base"):
    if module!="base":
        return modules.build(role,module,exam,level,holdout,seed)
    rng = random.Random(seed if seed is not None else secrets.randbits(96))
    count = (8 if exam else 5) + (level-1)*4
    prefix = ("K" if holdout else "R") + f"-{rng.getrandbits(64):016x}"
    ids = [f"{prefix}-{n}" for n in rng.sample(range(100, 999), count)]
    rows = []
    for i, label in enumerate(ids):
        fields = {}
        if role == "planner":
            fields = dict(open_dependencies=i % 3, priority=10 + i)
        elif role == "developer":
            fields = dict(count=[1, True, 0, 10, "3", 11, 5, None][i % 8])
        elif role == "teacher":
            fields = dict(prerequisites=[[], ["А"], ["А", "Б"], ["В"]][i % 4], level=1 + i % 2)
        elif role == "examiner":
            fields = dict(expected={"a": i, "b": i + 1}, actual={"a": i, "b": i + (i % 2)})
        elif role == "keeper":
            fields = dict(topic=["архив", "индекс", "каталог"][i % 3], version=i + 1)
        elif role == "engineer":
            fields = dict(checks=[[True, True], [], [False], [True]][i % 4], reviewed=i % 3 != 1)
        elif role in SCREENING:
            _,_,_,field,threshold,flag = SCREENING[role]
            fields = {field:max(0,threshold + (i % 3)-1), flag:i % 4 != 1}
        rows.append(dict(id=label, **fields))
    rng.shuffle(rows)
    data = {"records": rows}
    if role == "teacher":
        data.update(completed=["А", "Б"], target_level=2 if exam else 1)
    if level >= 2:
        for i, row in enumerate(rows):
            row["archived"] = i % 5 == 0
    if level == 3:
        data["max_results"] = 3
    return data


def solve(role, data):
    if data.get("module"):
        return modules.reference(role,data)
    rows = [r for r in data["records"] if not r.get("archived")]
    if role == "planner":
        selected = sorted((r for r in rows if r["open_dependencies"] == 0), key=lambda r: -r["priority"])
    elif role == "developer":
        selected = [r for r in rows if type(r["count"]) is not int or not 1 <= r["count"] <= 10]
    elif role == "teacher":
        selected = [r for r in rows if set(r["prerequisites"]) <= set(data["completed"]) and r["level"] == data["target_level"]]
    elif role == "examiner":
        selected = [r for r in rows if r["actual"] == r["expected"]]
    elif role == "keeper":
        selected = [max((r for r in rows if r["topic"] == t), key=lambda r: r["version"]) for t in sorted({r["topic"] for r in rows})]
    elif role in SCREENING:
        _,_,_,field,threshold,flag = SCREENING[role]
        selected = [r for r in rows if r[field] <= threshold and r[flag]]
    else:
        selected = [r for r in rows if r["reviewed"] and r["checks"] and all(r["checks"])]
    return [r["id"] for r in selected[:data.get("max_results")]]


def grade(expected, answer):
    ids = answer.get("ids") if isinstance(answer, dict) else None
    if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
        return False, "Нужно вернуть список строк ids."
    if ids == expected:
        return True, "Состав и порядок записей совпали с эталоном."
    if sorted(ids) == sorted(expected):
        return False, "Записи выбраны верно. Проверьте порядок."
    return False, f"Пропущены: {', '.join(x for x in expected if x not in ids) or '—'}. Лишние или повторные: {', '.join(dict.fromkeys(x for x in ids if x not in expected or ids.count(x) > 1)) or '—'}."

def assignment(role, data):
    if data.get("module"):
        return modules.instruction(role,data)
    text = LESSONS[role][3]
    if any("archived" in r for r in data["records"]):
        text += " До отбора исключи архивные записи (archived=true)."
    if "max_results" in data:
        text += f" Верни только первые {data['max_results']} результата."
    return text
