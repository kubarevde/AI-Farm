"""Read-only source snapshot and inert proposals. No Git or patch operations."""
import hashlib
from pathlib import Path

from .management import Problem, string

SOURCES=("curriculum.py","modules.py","engine.py")


def snapshot(name):
    if name not in SOURCES:
        raise Problem("Файл отсутствует в каталоге исходников для анализа.",404)
    content=Path(__file__).with_name(name).read_bytes()
    return {"path":name,"sha256":hashlib.sha256(content).hexdigest(),"content":content.decode()}


def propose(db,academy,req):
    source=snapshot(req.get("path"))
    if req.get("sha256")!=source["sha256"]:
        raise Problem("Откройте актуальную копию исходника.",409)
    return db.execute("INSERT INTO source_proposals(path,sha256,body,created) VALUES(?,?,?,?)",
        (source["path"],source["sha256"],string(req.get("body"),4000),academy.clock().isoformat())).lastrowid
