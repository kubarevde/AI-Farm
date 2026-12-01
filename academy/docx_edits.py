"""Addressed, reviewed OOXML edits with a separate structural verifier."""
from dataclasses import dataclass
import re
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .management import Problem
from .workspace_formats import MAIN, W, WORD, document, pack, parse, tree

OPEN=re.compile(rb"""<(?:[^>"']|"[^"]*"|'[^']*')+>""")
SPACE="{http://www.w3.org/XML/1998/namespace}space"
RUN_PROPERTIES=W+"rPr"
TEXT=W+"t"
HIGHLIGHT=W+"highlight"


def paragraphs(root):
    """Stable document-order addresses, including table relationships."""
    positions=[]
    tables={id(node):i for i,node in enumerate(root.iter(W+"tbl"))}

    def visit(node, address):
        if node.tag==W+"p":
            style=node.find(f"{W}pPr/{W}pStyle")
            positions.append((node,dict(address,paragraph=len(positions),
                                   style=style.get(W+"val") if style is not None else None)))
            return
        if node.tag==W+"tbl":
            address=dict(address,table=tables[id(node)])
        row=cell=0
        for child in node:
            if child.tag==W+"tr":
                visit(child,dict(address,row=row))
                row+=1
            elif child.tag==W+"tc":
                visit(child,dict(address,cell=cell))
                cell+=1
            else:
                visit(child,address)

    body=root.find(W+"body")
    if body is None:
        raise Problem("В документе отсутствует основной текст.")
    visit(body,{})
    return positions


def index(data):
    return index_xml(document(data)[MAIN])


def index_xml(data):
    root=tree(data)
    if root.tag!=W+"document":
        raise Problem("Ожидается основной документ Word.")
    fragments=[]
    for node,address in paragraphs(root):
        text="".join(e.text or "" for e in node.iter(TEXT))
        for offset in range(0,max(1,len(text)),4000):
            fragments.append(dict(address,offset=offset,text=text[offset:offset+4000]))
    pages=1+sum(e.get(W+"type")=="page" for e in root.iter(W+"br"))
    return {"fragments":fragments,"paragraphs":len(paragraphs(root)),"explicit_pages":pages}


def spans(raw):
    bounds={tag:[] for tag in (WORD+" p",WORD+" r",WORD+" t")}
    opened=[]
    def on_start(at,tag,attrs):
        if tag in bounds:
            item=[at,None]
            bounds[tag].append(item)
            opened.append((tag,item))
    def on_end(at,tag):
        if tag in bounds:
            _,item=opened.pop()
            close=OPEN.match(raw,at) if raw[at:at+2]==b"</" else None
            item[1]=close.end() if close else OPEN.match(raw,item[0]).end()
    parse(raw,on_start,on_end)
    return {tag.split(" ")[-1]:items for tag,items in bounds.items()}


@dataclass(frozen=True)
class Run:
    begin: int
    end: int
    raw: bytes
    text: str
    mark: str | None
    style: tuple
    prefix: bytes
    suffix: bytes


def signature(node, *, properties=False):
    if node is None:
        return None
    return (node.tag,tuple(sorted(node.attrib.items())),node.text or "",
            tuple(signature(child) for child in node if not(properties and child.tag==HIGHLIGHT)))


def load(raw):
    root=tree(raw)
    mapping=spans(raw)
    elems={tag:{id(element):span for element,span in zip(root.iter(W+tag),positions,strict=True)}
           for tag,positions in mapping.items()}
    return paragraphs(root),elems


def paragraph_runs(raw,node,elems):
    result=[]
    for run in node:
        if run.tag==W+"pPr":
            continue
        if run.tag!=W+"r" or [child.tag for child in run] not in ([TEXT],[RUN_PROPERTIES,TEXT]):
            raise Problem("Абзац с полями, ссылками, разрывами или вложенной разметкой требует отдельной правки.")
        t=run[-1]
        a,b=elems["r"][id(run)]
        left,right=elems["t"][id(t)]
        tag=OPEN.match(raw,left)
        if not tag or raw[right-6:right]!=b"</w:t>" or raw[a:a+4]!=b"<w:r":
            raise Problem("Поддерживаются простые текстовые фрагменты с префиксом w.")
        content=raw[tag.end():right-6]
        if len(t) or b"<" in content:
            raise Problem("Неоднозначная разметка текста.")
        value=t.text or ""
        props=run.find(RUN_PROPERTIES)
        marks=props.findall(HIGHLIGHT) if props is not None else []
        if len(marks)>1:
            raise Problem("Неоднозначное выделение Word.")
        mark=marks[0].get(W+"val") if marks else None
        shape=(tuple(sorted(run.attrib.items())),signature(props,properties=True),
               tuple(sorted((k,v) for k,v in t.attrib.items() if k!=SPACE)))
        if props is not None and not [e for e in props if e.tag!=HIGHLIGHT] and not props.attrib and not (props.text or "").strip():
            shape=(shape[0],None,shape[2])
        result.append(Run(a,b,raw[a:b],value,mark,shape,raw[a:tag.end()],raw[right-6:b]))
    return result


def group_edits(edits, count):
    if not isinstance(edits,list) or not 1<=len(edits)<=64:
        raise Problem("Допускается от 1 до 64 адресных изменений документа.")
    grouped={}
    for e in edits:
        if not isinstance(e,dict) or set(e)!={"paragraph","start","before","after","mark"}:
            raise Problem("Некорректный формат адресной правки.")
        p,start,before,after,mark=(e[k] for k in ("paragraph","start","before","after","mark"))
        if (type(p) is not int or not 0<=p<count or type(start) is not int or start<0
                or mark not in ("yellow","red",None) or not isinstance(before,str) or not isinstance(after,str)
                or max(len(before),len(after))>1600 or before==after or
                any(ord(c)<32 for c in before+after)):
            raise Problem("Некорректные границы или содержание правки.")
        grouped.setdefault(p,[]).append(e)
    for edits in grouped.values():
        edits.sort(key=lambda e:e["start"])
        for left,right in zip(edits,edits[1:]):
            if right["start"]==left["start"] or right["start"]<left["start"]+len(left["before"]):
                raise Problem("Адресные правки пересекаются.")
    return grouped


def distribute(runs,edits):
    """Specify exactly which original run supplies formatting for each new character."""
    intervals=[]
    offset=0
    for run in runs:
        intervals.append((offset,offset+len(run.text)))
        offset+=len(run.text)
    text="".join(r.text for r in runs)
    pieces=[[] for _ in runs]
    for e in edits:
        start=e["start"]
        end=start+len(e["before"])
        if not runs or start>len(text) or text[start:end]!=e["before"]:
            raise Problem("Адресная правка не соответствует исходному тексту.",409)
        if end==start:
            indexes=[i for i,(a,b) in enumerate(intervals) if a<=start<b] or [len(runs)-1]
        else:
            indexes=[i for i,(a,b) in enumerate(intervals) if a<end and b>start]
        remaining=e["after"]
        for pos,i in enumerate(indexes):
            a,b=intervals[i]
            lo=max(0,start-a)
            hi=min(b-a,end-a)
            take=len(remaining) if pos==len(indexes)-1 else hi-lo
            replacement,remaining=remaining[:take],remaining[take:]
            if not replacement and not e["before"]:
                raise Problem("Пустая вставка.")
            pieces[i].append((lo,hi,replacement,e["mark"]))
    return pieces


def cut(run,pieces):
    at=0
    for lo,hi,after,mark in pieces:
        if lo>at:
            yield run.text[at:lo],run.mark
        if after:
            if mark and run.mark:
                raise Problem("Участок уже имеет выделение, переход цвета требует отдельного решения.")
            yield after,mark or run.mark
        at=hi
    if len(run.text)>at:
        yield run.text[at:],run.mark


def markup(run,text,color):
    prefix=run.prefix
    if text!=text.strip():
        start=prefix.rfind(b"<w:t")
        t=prefix[start:]
        if b"xml:space" not in t:
            prefix=prefix[:-1]+b' xml:space="preserve">'
        else:
            prefix=prefix[:start]+re.sub(rb"""xml:space=(?:"[^"]*"|'[^']*')""",b'xml:space="preserve"',t,count=1)
    if color and color!=run.mark:
        tag=f'<w:highlight w:val="{color}"/>'.encode()
        if b"</w:rPr>" in prefix:
            prefix=prefix.replace(b"</w:rPr>",tag+b"</w:rPr>",1)
        elif re.search(rb'<w:rPr\s*/>',prefix):
            prefix=re.sub(rb'<w:rPr\s*/>',lambda _:b"<w:rPr>"+tag+b"</w:rPr>",prefix,count=1)
        elif b"<w:rPr" in prefix:
            raise Problem("Неподдерживаемое свойство форматирования.")
        else:
            pos=OPEN.match(prefix).end()
            prefix=prefix[:pos]+b"<w:rPr>"+tag+b"</w:rPr>"+prefix[pos:]
    return prefix+escape(text).encode()+run.suffix


def splice(raw,changes):
    chunks=[]
    last=0
    for a,b,value in sorted(changes):
        chunks.extend((raw[last:a],value))
        last=b
    return b"".join([*chunks,raw[last:]])


def edit(data,edits):
    parts=document(data)
    raw=parts[MAIN]
    plist,elems=load(raw)
    changes=[]
    for p,items in group_edits(edits,len(plist)).items():
        runs=paragraph_runs(raw,plist[p][0],elems)
        for run,patches in zip(runs,distribute(runs,items)):
            if patches:
                segments=list(cut(run,patches)) or [("",run.mark)]
                changes.append((run.begin,run.end,b"".join(markup(run,value,color) for value,color in segments)))
    parts[MAIN]=splice(raw,changes)
    return pack(parts,compressed=False)


def expected_runs(runs,edits):
    """Verification uses an independent character-coordinate ledger, not the editor."""
    flat="".join(run.text for run in runs)
    boundaries=[]
    n=0
    for run in runs:
        n+=len(run.text)
        boundaries.append(n)
    local=[[] for _ in runs]
    for e in edits:
        a=e["start"]
        b=a+len(e["before"])
        if not runs or a>len(flat) or flat[a:b]!=e["before"]:
            raise Problem("Устаревший исходный текст для проверки.",409)
        owners=[i for i,right in enumerate(boundaries) if right>a and
                (0 if i==0 else boundaries[i-1])<b] if b>a else []
        if not owners:
            owners=[next((i for i,end in enumerate(boundaries) if end>a),len(runs)-1)]
        offset=0
        for index in owners:
            begin=boundaries[index-1] if index else 0
            x=max(begin,a)
            y=min(boundaries[index],b)
            count=len(e["after"])-offset if index==owners[-1] else min(y-x,len(e["after"])-offset)
            local[index].append((x-begin,y-begin,e["after"][offset:offset+count],e["mark"]))
            offset+=count
    for run,regions in zip(runs,local):
        if not regions:
            yield run.text,run.mark,run.style,run.raw
            continue
        chunks=[]
        end=0
        for left,right,piece,color in regions:
            if left>end:
                chunks.append((run.text[end:left],run.mark))
            if piece:
                if color and run.mark:
                    raise Problem("Незапланированная замена прежнего выделения.",409)
                chunks.append((piece,color or run.mark))
            end=right
        if end<len(run.text):
            chunks.append((run.text[end:],run.mark))
        for value,color in chunks or [("",run.mark)]:
            yield value,color,run.style,None


def verify(original, edited, edits):
    old,new=document(original),document(edited)
    if old.keys()!=new.keys() or any(old[name]!=new[name] for name in old if name!=MAIN):
        raise Problem("Изменены посторонние части документа.",409)
    source,target=old[MAIN],new[MAIN]
    before,bsp=load(source)
    after,asp=load(target)
    if len(before)!=len(after):
        raise Problem("Изменено число абзацев.",409)
    changed=group_edits(edits,len(before))
    unplanned=[[],[]]
    for p,items in changed.items():
        bn,ba=before[p]
        an,aa=after[p]
        if ba!=aa:
            raise Problem("Изменена адресация абзаца.",409)
        for i,(node,mapping) in enumerate(((bn,bsp),(an,asp))):
            a,b=mapping["p"][id(node)]
            unplanned[i].append((a,b,b""))
        initial=paragraph_runs(source,bn,bsp)
        actual=paragraph_runs(target,an,asp)
        # Compare markup around all runs, then verify every actual run against the
        # required sequence of untouched bytes or attributed text.
        def shell(xml,p,node,runs):
            a,b=p["p"][id(node)]
            return splice(xml[a:b],[(r.begin-a,r.end-a,b"") for r in runs])
        if shell(source,bsp,bn,initial)!=shell(target,asp,an,actual):
            raise Problem("Изменена разметка абзаца вне фрагментов.",409)
        expected=list(expected_runs(initial,items))
        if len(expected)!=len(actual):
            raise Problem("Обнаружены незапланированные текстовые фрагменты.",409)
        for (value,color,style,raw),run in zip(expected,actual):
            if (value,color,style)!=(run.text,run.mark,run.style) or raw is not None and raw!=run.raw:
                raise Problem("Обнаружена незапланированная правка текста или форматирования.",409)
            if raw is None and value!=value.strip() and b'xml:space="preserve"' not in run.prefix and b"xml:space='preserve'" not in run.prefix:
                raise Problem("Изменено отображение пробелов.",409)
    if splice(source,unplanned[0])!=splice(target,unplanned[1]):
        raise Problem("Обнаружены правки незапланированных абзацев.",409)
    return {"edits":len(edits),"unchanged_parts":len(old)-1}
