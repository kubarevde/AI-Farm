import base64
import hashlib
from io import BytesIO
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

from academy import teams, workspaces
from academy.core import Academy, Problem
from academy.management import manage
from academy.workspace_formats import MAIN, WORD, pack, unpack, verify_docx
from academy.workspace_tools import TOOLS


def fixture_parts():
    return {
        "[Content_Types].xml": b"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
           <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
           <Default Extension="xml" ContentType="application/xml"/>
           <Default Extension="png" ContentType="image/png"/>
           <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
           <Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>
           <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
           <Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/></Types>""",
        "_rels/.rels": b"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
          <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>""",
        MAIN: f"""<?xml version="1.0" encoding="UTF-8"?>
          <w:document xmlns:w="{WORD}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
            <w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
            <w:r><w:rPr><w:b/><w:color w:val="008000"/></w:rPr><w:t>Оценка: 7 &amp; резерв</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Таблица</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
            <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>
            <w:r><w:t>Пункт</w:t></w:r></w:p><w:sectPr><w:headerReference w:type="default" r:id="header"/></w:sectPr>
            </w:body></w:document>""".encode(),
        "word/_rels/document.xml.rels": b"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
           <Relationship Id="header" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>
           <Relationship Id="style" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
           <Relationship Id="image" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>
           <Relationship Id="number" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/></Relationships>""",
        "word/styles.xml": f'<w:styles xmlns:w="{WORD}"><w:style w:type="paragraph" w:styleId="Heading1"/></w:styles>'.encode(),
        "word/header1.xml": f'<w:hdr xmlns:w="{WORD}"><w:p><w:r><w:t>Header</w:t></w:r></w:p></w:hdr>'.encode(),
        "word/numbering.xml": f'<w:numbering xmlns:w="{WORD}"><w:abstractNum w:abstractNumId="0"/><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'.encode(),
        "word/media/image1.png": base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg=="),
    }


def archive_entry(name, data=b"x", mode=0, compressed=False):
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        info = ZipInfo(name)
        info.create_system = 3
        info.external_attr = mode << 16
        archive.writestr(info, data, compress_type=ZIP_DEFLATED if compressed else None)
    return buf.getvalue()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.a=Academy(self.folder)

    def new(self, **opts):
        key=str(uuid4())
        workspaces.create(self.a,{"id":key,"goal":"Исправить «Оценка: 7» на «Оценка: 8»",**opts})
        return key

    def upload(self,key,name,data):
        return workspaces.upload(self.a,{"id":key,"name":name,"content":base64.b64encode(data).decode()})["id"]

    def approve(self,key):
        row=workspaces.report(self.a,key)
        return workspaces.approve(self.a,{"id":key,"revision":row["revision"]})

    def step(self,key,node):
        row=workspaces.report(self.a,key)
        return workspaces.step(self.a,{"id":key,"node":node,"revision":row["revision"]})

    def finish(self,key):
        for stage in ("analyze","apply","verify","export"):
            self.assertEqual(self.step(key,stage)["status"],"done",stage)

    def test_docx_full_cycle_and_restart(self):
        source=fixture_parts()
        doc=pack(source)
        key=self.new()
        original=self.upload(key,"report.docx",doc)
        plan=workspaces.plan(self.a,{"id":key})
        self.assertEqual(plan["tool"]["id"],"docx_replace")
        with self.assertRaises(Problem):
            self.step(key,"analyze")
        self.approve(key)
        with self.assertRaises(Problem):
            self.step(key,"apply")
        stale=workspaces.report(self.a,key)["revision"]
        self.assertEqual(self.step(key,"analyze")["status"],"done")
        self.assertEqual(self.step(key,"apply")["status"],"done")
        with self.assertRaises(Problem):
            with workspaces.download(self.a,key,original+1):
                pass
        self.a=Academy(self.folder)
        self.a.recover()
        with self.assertRaises(Problem):
            workspaces.step(self.a,{"id":key,"node":"apply","revision":stale})
        for stage in ("verify","export"):
            self.assertEqual(self.step(key,stage)["status"],"done")
        report=workspaces.report(self.a,key)
        self.assertEqual(report["status"],"done")
        files={f["name"]:f for f in report["files"]}
        with workspaces.download(self.a,key,files["workspace.zip"]["id"]) as (_,stream):
            final=stream.read()
        self.assertEqual(hashlib.sha256(final).hexdigest(),files["workspace.zip"]["sha256"])
        package=unpack(final)
        edited=unpack(package["results/result.docx"])
        self.assertEqual(edited.pop(MAIN),source.pop(MAIN).replace("Оценка: 7".encode(),"Оценка: 8".encode()))
        self.assertEqual(edited,source)
        self.assertEqual(len([e for e in report["events"] if e["detail"]=="apply" and e["action"]=="done"]),1)

    def test_independent_verification_rejects_part_and_format_damage(self):
        original=pack(fixture_parts())
        good=TOOLS["docx_replace"].run([original],{"before":"Оценка: 7","after":"Оценка: 8"})["result.docx"]
        self.assertTrue(verify_docx(original,good,"Оценка: 7","Оценка: 8")["passed"])
        for name in (MAIN,"word/styles.xml","word/media/image1.png"):
            with self.subTest(name=name):
                tampered=unpack(good)
                if name==MAIN:
                    tampered[name]=tampered[name].replace(b"<w:b/>",b"")
                else:
                    tampered[name]+=b" "
                with self.assertRaises(Problem):
                    verify_docx(original,pack(tampered),"Оценка: 7","Оценка: 8")
        metadata=TOOLS["docx_read"].run([original],{})
        self.assertEqual(metadata["paragraphs"][0]["style"],"Heading1")
        self.assertEqual(metadata["paragraphs"][0]["bold_runs"],1)
        self.assertEqual(metadata["tables"],[[["Таблица"]]])

    def test_bounded_archive_and_workspace_permissions(self):
        for path in ("../outside", "/absolute", "C:/file", "folder\\file", "CON.txt"):
            with self.subTest(path=path),self.assertRaises(Problem):
                unpack(archive_entry(path))
        with self.assertRaises(Problem):
            unpack(archive_entry("link",mode=stat.S_IFLNK|0o777))
        with self.assertRaises(Problem):
            unpack(archive_entry("bomb",b"x"*1048576,compressed=True))
        key,other=self.new(),self.new()
        secret=self.upload(other,"private.txt",b"other workspace private data")
        for path in ("/etc/passwd","../../secret"):
            with self.assertRaises(Problem):
                self.upload(key,path,b"request")
        with self.assertRaises(Problem):
            self.upload(key,"huge",b"x"*1048577)
        with self.assertRaises(Problem):
            workspaces.plan(self.a,{"id":key,"tool":"text_read","files":[secret]})
        for tool in ("shell","python",["text_read"]):
            with self.assertRaises(Problem):
                workspaces.plan(self.a,{"id":key,"tool":tool})
        with self.assertRaises(Problem):
            with workspaces.download(self.a,key,secret):
                pass

    def test_stop_and_space_limits(self):
        key=self.new(max_bytes=1048576)
        self.upload(key,"full.bin",b"x"*1048576)
        with self.assertRaises(Problem):
            self.upload(key,"next.txt",b"x")
        workspaces.stop(self.a,{"id":key})
        self.assertEqual(workspaces.report(self.a,key)["status"],"stopped")
        self.assertTrue(all(n["status"]=="cancelled" for n in workspaces.report(self.a,key)["nodes"]))
        with self.assertRaises(Problem):
            self.upload(key,"stopped.txt",b"x")

    def test_other_registered_tools(self):
        old=b"a\na\nb\n"
        new=b"b\nc\n"
        self.assertEqual(TOOLS["text_compare"].run([old,new],{}),{"removed":2,"added":1})
        self.assertEqual(TOOLS["text_search"].run([old],{"query":"a"})["count"],2)
        self.assertEqual(TOOLS["text_read"].run([old],{})["text"],old.decode())
        self.assertEqual(TOOLS["text_extract"].run([b'{"a":1}'],{"format":"json"}),{"value":{"a":1}})
        self.assertEqual(TOOLS["text_extract"].run([b"a,b\n1,2"],{"format":"csv"})["rows"][1],["1","2"])
        self.assertEqual(TOOLS["zip_unpack"].run([pack({"a.txt":old})],{}),{"a.txt":old})
        self.assertEqual(TOOLS["checksum"].run([old],{})["files"][0]["sha256"],hashlib.sha256(old).hexdigest())
        key=self.new(goal="Создай текст")
        workspaces.plan(self.a,{"id":key,"tool":"text_create","parameters":{"value":"текст"}})
        self.approve(key)
        self.finish(key)

    def test_model_proposal_needs_explicit_run_and_approval(self):
        key=self.new(models=["simulator"])
        self.upload(key,"report.docx",pack(fixture_parts()))
        report=workspaces.report(self.a,key)
        node=report["nodes"][0]
        self.assertEqual(node["model"],"simulator")
        self.assertIsNone(report["plan"])
        request={"id":key,"run":str(uuid4()),"model":"simulator","revision":report["revision"]}
        with self.assertRaises(Problem):
            teams.step(self.a,{**request,"node":"propose"})
        self.assertEqual(workspaces.model_plan(self.a,request)["status"],"passed")
        self.assertEqual(workspaces.model_plan(self.a,request)["status"],"passed")
        report=workspaces.report(self.a,key)
        self.assertFalse(report["approved"])
        self.assertEqual(report["totals"]["calls"],1)
        self.assertEqual(report["plan"]["tool"]["id"],"docx_replace")
        self.approve(key)
        self.finish(key)

    def test_untrusted_model_cannot_add_tool_or_access_other_workspace(self):
        for candidate in ({"tool":"shell","files":[],"parameters":{}},
                          {"tool":"text_read","files":[999999],"parameters":{}}):
            key=self.new(models=["simulator"])
            report=workspaces.report(self.a,key)
            request={"id":key,"run":str(uuid4()),"model":"simulator","revision":report["revision"]}
            with patch("academy.providers.invoke",return_value={"answer":candidate,"usage":0}):
                workspaces.model_plan(self.a,request)
            self.assertIsNone(workspaces.report(self.a,key)["plan"])
            self.assertEqual(workspaces.report(self.a,key)["totals"]["calls"],1)
            with self.assertRaises(Problem):
                self.approve(key)
            workspaces.plan(self.a,{"id":key,"tool":"text_create","parameters":{"value":"approved manually"}})
            self.approve(key)
            self.finish(key)

    def test_registered_comparison_skill_and_independent_result(self):
        skill=manage(self.a,"tool_draft",{"need":"Сравнить строки"})["result"]
        manage(self.a,"tool_check",{"id":skill})
        manage(self.a,"tool_approve",{"id":skill})
        key=self.new(goal="Сравнить версии")
        first=self.upload(key,"old.txt",b"a\na\nb\n")
        second=self.upload(key,"new.txt",b"b\nc\n")
        plan=workspaces.plan(self.a,{"id":key,"tool":"text_compare","files":[first,second]})
        self.assertEqual(plan["skill_version"],skill)
        self.approve(key)
        self.finish(key)
        item=next(f for f in workspaces.report(self.a,key)["nodes"] if f["id"]=="apply")
        self.assertEqual(item["result"]["tool"],f"Skill Factory #{skill}")

    def test_docx_rejects_external_xml_and_duplicated_archive_names(self):
        variants=(
            {"word/_rels/document.xml.rels":b'<Relationships><Relationship TargetMode="External"/></Relationships>'},
            {MAIN:b'<!DOCTYPE document [<!ENTITY probe SYSTEM "file:///etc/passwd">]><document>&probe;</document>'},
            {"word/embeddings/object.bin":b"active content"},
        )
        for changes in variants:
            with self.subTest(changes=changes),self.assertRaises(Problem):
                TOOLS["docx_read"].run([pack(fixture_parts()|changes)],{})
        data=BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr("a.txt",b"x")
            archive.writestr("A.txt",b"y")
        with self.assertRaises(Problem):
            unpack(data.getvalue())
