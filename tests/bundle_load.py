"""Measure the 40-document, 280-page pipeline with the real isolated workers."""
import json
from time import perf_counter

from test_bundle import BundleTests


def benchmark():
    fixture=BundleTests()
    fixture.setUp()
    try:
        fixture.start()
        measurements={}
        for stage in ("unpack","registry","index","extract","reconcile","edit","verify","export"):
            if stage=="edit":
                fixture.approve()
            elif stage=="export":
                fixture.accept()
            started=perf_counter()
            result=fixture.step(stage)
            measurements[stage]={"seconds":round(perf_counter()-started,3),**result}
        objects=list(fixture.a.storage.objects.iterdir())
        return {"stages":measurements,"bytes_in_objects":sum(p.stat().st_size for p in objects),
                "objects":len(objects),"source_documents":len(fixture.documents),
                "source_docx_bytes":sum(map(len,fixture.documents.values()))}
    finally:
        fixture.doCleanups()


if __name__=="__main__":
    print(json.dumps(benchmark(),ensure_ascii=False,indent=2))
