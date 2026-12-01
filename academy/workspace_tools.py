"""Approved built-in, byte-oriented tool contracts for workspace graphs."""
from collections import Counter
from dataclasses import dataclass
import csv
from hashlib import sha256
from io import StringIO
import json

from .management import Problem
from .workspace_formats import describe_docx, pack, replace_docx, unpack, verify_docx

REPORT = {"type": "object"}


@dataclass(frozen=True)
class Tool:
    title: str
    args: tuple
    files: tuple
    run: object
    result: str = "report"

    def contract(self, key):
        return {"id": key, "version": 1, "title": self.title,
                "input": {"files": list(self.files), "parameters": {arg: "string" for arg in self.args}},
                "output": REPORT | {"kind": self.result},
                "permissions": ["workspace:read", "workspace:write-result"],
                "limits": {"network": False, "file_bytes": 1048576, "archive_entries": 128}}


def text(data):
    try:
        value = data.decode("utf-8")
    except UnicodeError as exc:
        raise Problem("Требуется текст UTF-8.") from exc
    if "\x00" in value:
        raise Problem("Двоичный файл нельзя обработать как текст.")
    return value


def read(files, args):
    source = text(files[0])
    return {"text": source[:16000], "characters": len(source), "truncated": len(source)>16000}


def search(files, args):
    needle = args["query"]
    hits = []
    count = 0
    for i, line in enumerate(text(files[0]).splitlines(), 1):
        if needle in line:
            count += 1
            if len(hits)<50:
                hits.append({"line":i,"text":line[:1000]})
    return {"matches":hits,"count":count}


def extract(files, args):
    src = text(files[0])
    try:
        if args["format"] == "json":
            parsed = json.loads(src, parse_constant=lambda _: None)
            encoded = json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode()
            if len(encoded) > 40000:
                raise Problem("Структурированный результат превышает лимит.", 413)
            return {"value": parsed}
        if args["format"] == "csv":
            reader = csv.reader(StringIO(src, newline=""), strict=True)
            rows = []
            for row in reader:
                if len(rows) == 51:
                    break
                rows.append([value[:500] for value in row[:30]])
            return {"rows": rows[:50], "truncated_rows": len(rows)>50, "max_columns": 30}
    except (ValueError, RecursionError, UnicodeError, csv.Error) as exc:
        raise Problem("Некорректный структурированный файл.") from exc
    raise Problem("Доступны форматы json и csv.")


def edit(files, args):
    if not files:
        return {"result.txt": args["value"].encode()}
    source = text(files[0])
    if source.count(args["before"]) != 1:
        raise Problem("Требуется одно совпадение исходного текста.")
    return {"result.txt": source.replace(args["before"], args["after"], 1).encode()}


def docx(files, args):
    return {"result.docx": replace_docx(files[0], args["before"], args["after"])}


def checksums(files, args):
    return {"files": [{"sha256": sha256(data).hexdigest(), "bytes": len(data)} for data in files]}


def compare(files, args):
    before, after = map(text, files)
    old, new = Counter(before.splitlines()), Counter(after.splitlines())
    return {"added":sum((new-old).values()),"removed":sum((old-new).values())}


def verified_edit(tool, files, args, output):
    if tool == "docx_replace":
        return verify_docx(files[0], output["result.docx"], args["before"], args["after"])
    if tool == "text_replace":
        left, right = text(files[0]).split(args["before"], 1)
        if output != {"result.txt": (left+args["after"]+right).encode()}:
            raise Problem("Обнаружены непредусмотренные изменения.",409)
        return {"passed":True,"change":{"before":args["before"],"after":args["after"]}}
    if tool == "text_create" and output != {"result.txt": args["value"].encode()}:
        raise Problem("Созданный файл не соответствует плану.",409)
    return {"passed":True,"checks":["registered contract","stored SHA-256"]}


TOOLS = {
    "docx_replace": Tool("Точечная замена в DOCX", ("before","after"), ("source",), docx, "files"),
    "docx_read": Tool("Структура DOCX", (), ("source",), lambda f,a: describe_docx(f[0])),
    "text_read": Tool("Чтение текста", (), ("source",), read),
    "text_search": Tool("Поиск по тексту", ("query",), ("source",), search),
    "text_extract": Tool("Извлечение JSON или CSV", ("format",), ("source",), extract),
    "text_replace": Tool("Точечная замена в тексте", ("before","after"), ("source",), edit, "files"),
    "text_create": Tool("Создание текста", ("value",), (), edit, "files"),
    "text_compare": Tool("Сравнение строк", (), ("source","other"), compare),
    "zip_unpack": Tool("Безопасное извлечение ZIP", (), ("source",), lambda f,a: unpack(f[0]), "files"),
    "zip_export": Tool("Архивация файлов и отчёта", (), ("files",), lambda f,a: pack(f)),
    "checksum": Tool("Вычисление SHA-256", (), ("source",), checksums),
}
