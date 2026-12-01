"""Bounded ZIP and OOXML handling over bytes. No extraction to the host filesystem."""
from io import BytesIO
from pathlib import PurePosixPath, PureWindowsPath
import re
import stat
from unicodedata import normalize
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape
from zlib import error as InflateError
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from .management import Problem

FILE_LIMIT = 1024 * 1024
ZIP_LIMIT = 8 * FILE_LIMIT
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MAIN = "word/document.xml"
W = "{" + WORD + "}"


def name_of(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 120 or len(name.encode()) > 240
            or name != normalize("NFC", name) or re.search(r'[\\:\x00-\x1f\x7f<>|"*?]', name)
            or any(part in ("", ".", "..") or part.endswith((" ", "."))
                   or PureWindowsPath(part).is_reserved() for part in name.split("/"))):
        raise Problem("Недопустимое имя файла или путь.")
    return name


def unpack(data):
    parts = {}
    seen = set()
    try:
        with ZipFile(BytesIO(data)) as archive:
            items = archive.infolist()
            if len(items) > 128 or sum(i.file_size for i in items) > ZIP_LIMIT:
                raise Problem("Превышен лимит распакованного архива.", 413)
            for item in items:
                name = name_of(item.orig_filename.rstrip("/") if item.is_dir() else item.orig_filename)
                key = name.casefold()
                kind = stat.S_IFMT(item.external_attr >> 16)
                if (key in seen or kind not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                        or item.flag_bits & 1 or item.compress_type not in (ZIP_DEFLATED, ZIP_STORED)
                        or item.file_size > 200 * max(1, item.compress_size)):
                    raise Problem("Архив содержит недопустимую запись.")
                seen.add(key)
                if not item.is_dir():
                    with archive.open(item) as stream:
                        content = stream.read(item.file_size + 1)
                    if len(content) != item.file_size:
                        raise Problem("Размер записи архива не совпадает с объявленным.")
                    parts[name] = content
            file_keys = {name.casefold() for name in parts}
            for path in seen:
                parents = PurePosixPath(path).parents
                if any(str(parent) in file_keys for parent in parents):
                    raise Problem("Архив использует файл как каталог.")
    except (BadZipFile, EOFError, RuntimeError, NotImplementedError, ValueError, OSError, InflateError) as exc:
        raise Problem("Архив повреждён или использует неподдерживаемый формат.") from exc
    return parts


def pack(parts, *, compressed=True):
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED if compressed else ZIP_STORED) as archive:
        for name, content in sorted(parts.items()):
            archive.writestr(name_of(name), content)
    return out.getvalue()


def reject_xml(*_):
    raise Problem("DOCX использует неподдерживаемые объявления XML.")


def parse(data, start=None, end=None):
    if len(data) > FILE_LIMIT:
        raise Problem("Компонент XML превышает лимит.", 413)
    try:
        data.decode("utf-8")
        parser = expat.ParserCreate("UTF-8", " ")
        parser.StartDoctypeDeclHandler = reject_xml
        parser.EntityDeclHandler = reject_xml
        parser.ExternalEntityRefHandler = reject_xml
        parser.XmlDeclHandler = lambda _, encoding, __: (
            reject_xml() if encoding and encoding.upper() != "UTF-8" else None)
        parser.StartElementHandler = start and (lambda tag, attrs: start(parser.CurrentByteIndex, tag, attrs))
        parser.EndElementHandler = end and (lambda tag: end(parser.CurrentByteIndex, tag))
        parser.Parse(data, True)
    except (expat.ExpatError, UnicodeError) as exc:
        raise Problem("Повреждённый или неподдерживаемый XML DOCX.") from exc


def tree(data):
    parse(data)
    return ET.fromstring(data)


def document(data):
    parts = unpack(data)
    if MAIN not in parts or "[Content_Types].xml" not in parts:
        raise Problem("Ожидается пакет Word DOCX.")
    for name, content in parts.items():
        low = name.casefold()
        if ("/embeddings/" in low or "/activex/" in low or "vbaproject" in low
                or low.startswith("_xmlsignatures/")):
            raise Problem("Подписанные или активные пакеты DOCX не поддерживаются.")
        if low.endswith(".rels"):
            if any(e.get("TargetMode", "").casefold() == "external" for e in tree(content)):
                raise Problem("Внешние связи DOCX не поддерживаются.")
    types = tree(parts["[Content_Types].xml"])
    if not any(e.get("PartName") == "/" + MAIN and e.get("ContentType") ==
               "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" for e in types):
        raise Problem("Пакет не объявляет основной документ Word.")
    return parts


def describe_docx(data):
    parts = document(data)
    root = tree(parts[MAIN])
    if root.tag != W+"document":
        raise Problem("Ожидается основной документ Word.")
    paragraphs = []
    for p in root.iter(W+"p"):
        if len(paragraphs) >= 80:
            break
        style = p.find(f"{W}pPr/{W}pStyle")
        paragraphs.append({"text": "".join(e.text or "" for e in p.iter(W+"t"))[:1000],
                           "style": style.get(W+"val") if style is not None else None,
                           "bold_runs": sum(r.find(f"{W}rPr/{W}b") is not None for r in p.iter(W+"r")),
                           "italic_runs": sum(r.find(f"{W}rPr/{W}i") is not None for r in p.iter(W+"r"))})
    tables = []
    for table in list(root.iter(W+"tbl"))[:20]:
        tables.append([["".join(e.text or "" for e in cell.iter(W+"t"))[:512]
                        for cell in row.findall(W+"tc")[:20]] for row in table.findall(W+"tr")[:20]])
    styles = tree(parts["word/styles.xml"]) if "word/styles.xml" in parts else []
    return {"paragraphs": paragraphs, "tables": tables,
            "styles": [{"id": e.get(W+"styleId"), "type": e.get(W+"type")} for e in list(styles)[:100]],
            "parts": sorted(parts)}


def targets(data, before):
    root = tree(data)
    if root.tag != W+"document":
        raise Problem("Ожидается основной документ Word.")
    elements = list(root.iter(W+"t"))
    matches = [i for i, element in enumerate(elements) if before in (element.text or "")]
    if len(matches) != 1 or elements[matches[0]].text.count(before) != 1:
        raise Problem("Требуется одно совпадение внутри одного текстового фрагмента DOCX.")
    return matches[0], elements


def text_spans(raw):
    spans = []
    tag = WORD + " t"
    start_tag = re.compile(rb"""<(?:[^>"']|"[^"]*"|'[^']*')+>""")
    current = None

    def start(index, name, _):
        nonlocal current
        if name == tag:
            if current is not None:
                raise Problem("Вложенный текстовый элемент DOCX.")
            current=index

    def end(index, name):
        nonlocal current
        if name == tag:
            opening=start_tag.match(raw,current)
            if not opening or index<opening.end():
                raise Problem("Неподдерживаемый текстовый элемент DOCX.")
            spans.append((opening.end(),index))
            current=None

    parse(raw,start,end)
    return spans


def replace_docx(data, before, after):
    parts = document(data)
    raw = parts[MAIN]
    target, elements = targets(raw, before)
    left,b = text_spans(raw)[target]
    content = raw[left:b]
    value = elements[target].text
    updated = value.replace(before, after, 1)
    leading = lambda s: s[:len(s)-len(s.lstrip())]
    trailing = lambda s: s[len(s.rstrip()):]
    if b"<" in content or (leading(value), trailing(value)) != (leading(updated), trailing(updated)):
        raise Problem("Изменение потребовало бы изменения структуры или режима пробелов DOCX.")
    parts[MAIN] = raw[:left] + escape(updated).encode() + raw[b:]
    return pack(parts, compressed=False)


def verify_docx(source, result, before, after):
    old, new = document(source), document(result)
    if old.keys() != new.keys() or any(old[n] != new[n] for n in old if n != MAIN):
        raise Problem("Изменены посторонние компоненты DOCX.", 409)
    index, elements = targets(old[MAIN], before)
    original, edited = tree(old[MAIN]), tree(new[MAIN])
    original_elements = list(original.iter(W+"t"))
    replacement = elements[index].text.replace(before, after, 1)
    original_elements[index].text = replacement
    a,b=text_spans(old[MAIN])[index]
    edited_spans=text_spans(new[MAIN])
    if len(edited_spans)!=len(elements):
        raise Problem("Изменено число текстовых элементов DOCX.",409)
    c,d=edited_spans[index]
    same_structure=old[MAIN][:a]==new[MAIN][:c] and old[MAIN][b:]==new[MAIN][d:]
    if not same_structure or ET.tostring(original,encoding="utf-8") != ET.tostring(edited,encoding="utf-8"):
        raise Problem("DOCX содержит непредусмотренные изменения.", 409)
    return {"passed": True, "scope": MAIN, "unchanged_parts": len(old)-1,
            "change": {"before": before, "after": after, "text_element": index}}
