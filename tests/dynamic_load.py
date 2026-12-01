"""Measure checked streaming inventory and DOCX text search in the real worker."""
from io import BytesIO
import json
from hashlib import sha256
from random import Random
import struct
from time import perf_counter
import zlib

from academy import workspaces
from academy.workspace_formats import pack
from test_orchestration import OrchestrationTests, example
from test_workspaces import fixture_parts


def corpus():
    size=960
    mem=Random(81)
    rows=b"".join(b"\0"+mem.randbytes(size*3) for _ in range(size))
    def chunk(tag,value):
        return struct.pack(">I",len(value))+tag+value+struct.pack(">I",zlib.crc32(tag+value))
    png=(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",size,size,8,2,0,0,0))
         +chunk(b"IDAT",zlib.compress(rows))+chunk(b"IEND",b""))
    document=pack(fixture_parts()|{"word/media/image1.png":png},compressed=False)
    members={"reports/001.docx":document}
    for i in range(2,181):
        original=fixture_parts()
        original["word/header1.xml"]=original["word/header1.xml"].replace(b"Header",str(i).encode())
        members[f"reports/{i:03}.docx"]=pack(original)
    return document,pack(members,compressed=False)


def benchmark():
    fixture=OrchestrationTests()
    fixture.setUp()
    try:
        ac=fixture.app()
        key=fixture.create(ac)
        doc,archive=corpus()
        def add(data,name):
            return workspaces.upload_stream(ac,key,name,len(data),BytesIO(data))["id"]
        doc_id=add(doc,"scan.docx")
        archive_id=add(archive,"collection.zip")
        plan=example(file=doc_id)
        plan["nodes"].insert(-1,{"id":"inventory","op":"inventory","inputs":[archive_id]})
        fixture.draft(ac,key,plan)
        timings={}
        for node in ("data","inventory"):
            started=perf_counter()
            result=fixture.stage(ac,key,node)
            assert result["status"]=="done",result
            timings[node]={"seconds":round(perf_counter()-started,3),"result":result["result"]}
        manifest=timings["inventory"]["result"]
        assert manifest["count"]==180 and manifest["entries"][0]["sha256"]==sha256(doc).hexdigest()
        assert "Оценка" in timings["data"]["result"]["evidence"][0]["text"]
        stats={k:v["result"]["resources"]|{"seconds":v["seconds"]} for k,v in timings.items()}
        return {"docx_bytes":len(doc),"zip_bytes":len(archive),"members":manifest["count"],
                "expanded_bytes":manifest["expanded_bytes"],"worker":stats}
    finally:
        fixture.doCleanups()


if __name__=="__main__":
    print(json.dumps(benchmark(),ensure_ascii=False,indent=2))
