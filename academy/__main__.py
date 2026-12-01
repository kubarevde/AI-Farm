"""Локальная панель. Один экземпляр сервера владеет каталогом данных."""
import argparse
import base64
import hmac
import secrets
import shutil
from contextlib import closing
import fcntl
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import engine, trials, factory, source_review, router, selfdev, teams, workspaces, bundle_control, orchestration, api_manager, control_center, operator
from .curriculum import LESSONS
from .management import string
from .core import Academy, Problem
from .management import manage
from .storage import open_regular

STATIC = Path(__file__).with_name("static")
ASSETS = {"/experience.js": ("experience.js", "text/javascript"),"/control-center.js": ("control-center.js","text/javascript"),"/api-manager.js": ("api-manager.js","text/javascript"),"/workspaces.js": ("workspaces.js","text/javascript"), "/teams.js": ("teams.js","text/javascript"), "/selfdev.js": ("selfdev.js","text/javascript"), "/factory.js": ("factory.js","text/javascript"), "/engine.js": ("engine.js","text/javascript"), "/sections.js": ("sections.js","text/javascript"), "/": ("index.html","text/html"), "/app.js": ("app.js","text/javascript"), "/style.css": ("style.css","text/css")}


TEAM_POST={"/api/teams":teams.create,"/api/teams/step":teams.step,"/api/teams/stop":teams.stop,
           "/api/teams/decision":teams.approve,"/api/team-suites":teams.make_suite}


WORKSPACE_POST={
    "/api/workspaces":workspaces.create, "/api/workspaces/upload":workspaces.upload,
    "/api/workspaces/plan":workspaces.plan, "/api/workspaces/model-plan":workspaces.model_plan, "/api/workspaces/approve":workspaces.approve,
    "/api/workspaces/step":workspaces.step, "/api/workspaces/stop":workspaces.stop,
    "/api/workspaces/cleanup":workspaces.cleanup,
    "/api/workspaces/bundle-plan":bundle_control.configure,
    "/api/workspaces/bundle-approve":bundle_control.approve,
    "/api/workspaces/bundle-control":bundle_control.control,
    "/api/workspaces/bundle-accept":bundle_control.accept,
    "/api/workspaces/bundle-consent":bundle_control.consent,
    "/api/workspaces/dynamic-draft":orchestration.draft,
    "/api/workspaces/dynamic-approve":orchestration.approve,
    "/api/workspaces/dynamic-preview":orchestration.preview,
    "/api/workspaces/dynamic-consent":orchestration.consent,
    "/api/workspaces/dynamic-send":orchestration.send,
    "/api/workspaces/dynamic-step":orchestration.local,
}

MANAGER_POST={
    "/api/api-manager/providers":api_manager.save,
    "/api/api-manager/refresh":api_manager.refresh,
    "/api/api-manager/state":api_manager.toggle,
    "/api/api-manager/models":api_manager.models_edit,
    "/api/api-manager/model":api_manager.model_edit,
    "/api/api-manager/diagnostics":api_manager.diagnostic_prepare,
    "/api/api-manager/diagnostics/step":api_manager.diagnostic_step,
}


CENTER_POST={
    "/api/control-center":control_center.plan,
    "/api/control-center/prepare":control_center.prepare,
    "/api/control-center/send":control_center.send,
    "/api/control-center/control":control_center.control,
    "/api/control-center/network":control_center.network,
    "/api/control-center/project":control_center.project_cap,
}


class Handler(BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        credential = self.server.panel_auth
        if credential is None:
            host = self.headers.get("Host", "").partition(":")[0].lower()
            if host in ("localhost", "127.0.0.1"):
                return True
            self.send_error(403)
            return False
        if self.command == "GET" and self.path == "/health":
            return True
        provided = self.headers.get("Authorization", "").encode("latin-1")
        if hmac.compare_digest(provided, credential):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="AI Farm"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def write(self, status, data, content_type="application/json", attachment=None, size=None):
        if content_type == "application/json":
            data = json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type+"; charset=utf-8")
        self.send_header("Content-Length", str(len(data) if size is None else size))
        if attachment:
            self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+quote(attachment,safe=""))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try:
            if size is None:
                self.wfile.write(data)
            else:
                shutil.copyfileobj(data,self.wfile,length=1024**2)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ASSETS:
            name,kind = ASSETS[path]
            return self.write(200,(STATIC/name).read_bytes(),kind)
        if path == "/health":
            return self.write(200,{"status":"ok"})
        if path == "/api/state":
            return self.write(200,self.server.academy.info())
        try:
            service=self.server.academy
            q={k:v[-1] for k,v in parse_qs(urlsplit(self.path).query).items()}
            if path=="/api/workspaces":
                return self.write(200,workspaces.directory(service))
            if path=="/api/workspace-tools":
                return self.write(200,[tool.contract(key) for key,tool in workspaces.TOOLS.items()])
            if path.startswith("/api/workspaces/"):
                suffix=path.removeprefix("/api/workspaces/")
                if "/bundle/" in suffix:
                    key,_,kind=suffix.partition("/bundle/")
                    offset=router.limit({"offset":int(q["offset"])} if q.get("offset","").isascii() and
                        q.get("offset","").isdecimal() and len(q["offset"])<5 else {},"offset",0,0,3500)
                    return self.write(200,bundle_control.view(service,key,kind,q.get("q"),offset))
                source="/sources/" in suffix
                key,sep,file_id=suffix.partition("/sources/" if source else "/files/")
                if not sep:
                    return self.write(200,workspaces.report(service,key))
                if not file_id.isascii() or not file_id.isdecimal() or len(file_id)>18:
                    raise Problem("Идентификатор файла недопустим.",404)
                with workspaces.download(service,key,int(file_id),source=source) as (item,stream):
                    return self.write(200,stream,"application/octet-stream",attachment=item["name"],size=item["size"])
            if path.startswith("/api/team-suites/"):
                return self.write(200,teams.suite_report(service,path.removeprefix("/api/team-suites/")))
            if path.startswith("/api/teams/"):
                return self.write(200,teams.report(service,path.removeprefix("/api/teams/")))
            if path=="/api/selfdev/index":
                return self.write(200,selfdev.index(q.get("q","")[:160]))
            if path=="/api/selfdev":
                return self.write(200,selfdev.state(service))
            if path.startswith("/api/selfdev/"):
                return self.write(200,selfdev.state(service,path.removeprefix("/api/selfdev/")))
            if path.startswith("/api/tasks/"):
                return self.write(200,router.inspect(service,path.removeprefix("/api/tasks/")))
            if path=="/api/source":
                return self.write(200,source_review.snapshot(q.get("file")))
            if path=="/api/operator/resources":
                return self.write(200,operator.resources(service))
            if path=="/api/operator/approvals":
                return self.write(200,operator.approvals(service))
            if path=="/api/control-center":
                return self.write(200,control_center.view(service))
            if path.startswith("/api/control-center/agents/"):
                return self.write(200,control_center.agent_report(service,path.rsplit("/",1)[1]))
            if path.startswith("/api/control-center/"):
                return self.write(200,control_center.view(service,path.rsplit("/",1)[1]))
            if path=="/api/api-manager":
                return self.write(200,api_manager.summary(service))
            if path.startswith("/api/api-manager/catalog/"):
                return self.write(200,api_manager.catalog(service,path.rsplit("/",1)[1]))
            if path.startswith("/api/api-manager/diagnostics/"):
                return self.write(200,api_manager.diagnostic_view(service,path.rsplit("/",1)[1]))
            if path=="/api/profile":
                role,model=q.get("role"),q.get("model","simulator")
                if role not in LESSONS or model not in service.models:
                    raise Problem("Неизвестная роль или модель.")
                with closing(service.connect()) as db:
                    return self.write(200,engine.profile(db,role,string(q.get("project","AI Academy"),100),model,trials.environment(service,model)))
            if path=="/api/route":
                with closing(service.connect()) as db:
                    row=db.execute("""SELECT * FROM series WHERE role=? AND module=? AND level=? AND project=?
                        ORDER BY rowid DESC LIMIT 1""",(q.get("role"),q.get("module","base"),q.get("level","1"),q.get("project","AI Academy"))).fetchone()
                    report=trials.summary(db,service,row) if row else {}
                return self.write(200,{"series":report.get("id"),"model":report.get("recommended"),
                                       "rule":"Все задания завершённой сопоставимой серии пройдены. Минимальный заданный cost_rank среди подтверждённых профилей."})
            if path=="/api/export":
                use=q.get("use")
                if use not in engine.USES: raise Problem("Неизвестная цель экспорта.")
                self.send_response(200)
                self.send_header("Content-Type","application/x-ndjson")
                self.send_header("Content-Disposition",f'attachment; filename="academy-{use}.jsonl"')
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                with closing(service.connect()) as db:
                    for example in engine.export_examples(db,use):
                        self.wfile.write((json.dumps(example,ensure_ascii=False)+"\n").encode())
                return
            if path.startswith("/api/runs/") and "/files/" in path:
                run,_,name=path.removeprefix("/api/runs/").partition("/files/")
                row=service.run_detail(run)
                file=next((f for f in row["payload"].get("files",[]) if f["name"]==name and row["mode"]=="practice"),None)
                if file is None: raise Problem("Учебный файл не найден.",404)
                self.send_response(200)
                self.send_header("Content-Type","application/octet-stream")
                self.send_header("Content-Disposition",f'attachment; filename="{file["name"]}"')
                self.end_headers()
                self.wfile.write(file["content"].encode())
                return
            if path.startswith("/api/runs/"):
                return self.write(200,self.server.academy.run_detail(path.removeprefix("/api/runs/")))
            raise Problem("Страница не найдена.",404)
        except Problem as exc:
            self.write(exc.status,{"error":str(exc)})

    def do_POST(self):
        try:
            if self.path != "/api/workspaces/upload-file" and self.path != "/api/runs" and self.path!="/api/tools/run" and self.path not in ("/api/tasks","/api/tasks/step","/api/tasks/stop") and self.path not in ("/api/selfdev","/api/selfdev/check","/api/selfdev/decision") and self.path not in TEAM_POST and self.path not in MANAGER_POST and self.path not in CENTER_POST and self.path not in WORKSPACE_POST and not self.path.startswith("/api/actions/"):
                raise Problem("Страница не найдена.",404)
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                raise Problem("Источник запроса не совпадает с адресом панели.",403)
            raw=self.path=="/api/workspaces/upload-file"
            kind="application/octet-stream" if raw else "application/json"
            if self.headers.get_content_type() != kind or self.headers.get("X-Academy-Request") != "manual":
                raise Problem("Ожидается ручной запрос с корректным типом данных.",415)
            sizes=self.headers.get_all("Content-Length",[])
            if self.headers.get("Transfer-Encoding") or len(sizes)!=1 or not sizes[0].isascii() or not sizes[0].isdecimal() or len(sizes[0])>10:
                raise Problem("Требуется одно корректное поле Content-Length.",411)
            length=int(sizes[0])
            if raw:
                name=unquote(self.headers.get("X-Workspace-Filename",""),errors="strict")
                result=workspaces.upload_stream(self.server.academy,self.headers.get("X-Workspace-Id"),name,length,self.rfile)
                return self.write(200,result)
            limit = workspaces.UPLOAD_LIMIT if self.path=="/api/workspaces/upload" else 65536 if self.path in MANAGER_POST else 8192
            if not 0 < length <= limit:
                raise Problem("Недопустимый размер запроса.",413)
            req = json.loads(self.rfile.read(length))
            if not isinstance(req,dict):
                raise Problem("Ожидается JSON-объект.")
            if self.path == "/api/runs":
                result = self.server.academy.run(req)
            elif self.path in ("/api/tasks","/api/tasks/step","/api/tasks/stop"):
                service=self.server.academy
                if self.path=="/api/tasks":
                    result=router.create(service,req)
                elif self.path=="/api/tasks/step":
                    result=router.step(service,req.get("task"),req.get("id"),req.get("model"),req.get("position"))
                else:
                    result=router.stop(service,req.get("task"))
            elif self.path in ("/api/selfdev","/api/selfdev/check","/api/selfdev/decision"):
                service=self.server.academy
                if self.path=="/api/selfdev":
                    result=selfdev.create(service,req)
                elif self.path=="/api/selfdev/check":
                    result=selfdev.run_checks(service,req.get("id"))
                else:
                    result=selfdev.decide(service,req.get("id"),req)
            elif self.path in CENTER_POST:
                result=CENTER_POST[self.path](self.server.academy,req)
            elif self.path in MANAGER_POST:
                result=MANAGER_POST[self.path](self.server.academy,req)
            elif self.path in WORKSPACE_POST:
                result=WORKSPACE_POST[self.path](self.server.academy,req)
            elif self.path in TEAM_POST:
                result=TEAM_POST[self.path](self.server.academy,req)
            elif self.path=="/api/tools/run":
                with self.server.academy.transaction() as db:
                    if db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone():
                        raise Problem("Дождитесь окончания занятия.",409)
                    row=db.execute("SELECT id FROM tool_versions WHERE active=1").fetchone()
                    version=factory.get(db,req.get("version",row[0] if row else None),approved=True)
                    result={"version":version["id"],"output":factory.sandbox(json.loads(version["code"]),[req.get("input")],self.server.academy.cancel)[0]}
            else:
                result = manage(self.server.academy,self.path.removeprefix("/api/actions/"),req)
            self.write(200,result)
        except Problem as exc:
            self.write(exc.status,{"error":str(exc)})
        except (ValueError, UnicodeError):
            self.write(400,{"error":"Некорректный запрос."})

    def setup(self):
        super().setup()
        self.connection.settimeout(15)


def main():
    p = argparse.ArgumentParser(description="AI Academy")
    p.add_argument("--host",default="127.0.0.1")
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--data",default=os.getenv("ACADEMY_DATA","data"))
    p.add_argument("--require-auth",action="store_true",default=os.getenv("ACADEMY_REQUIRE_AUTH")=="1")
    args = p.parse_args()
    os.umask(0o077)
    folder = Path(args.data)
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/".server.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            p.exit(1,"Другой экземпляр уже использует этот каталог данных.\n")
        service = Academy(folder)
        with ThreadingHTTPServer((args.host,args.port),Handler) as server:
            server.panel_auth = None
            if args.require_auth or args.host not in ("localhost", "127.0.0.1"):
                password_file = folder / ".panel-password"
                try:
                    with password_file.open("x") as output:
                        output.write(secrets.token_urlsafe(32))
                except FileExistsError:
                    pass
                try:
                    with open_regular(password_file) as secret:
                        if os.fstat(secret.fileno()).st_mode & 0o077:
                            p.exit(1, "Требуется приватный файл .panel-password с правами 0600.\n")
                        password=secret.read(257).strip()
                except Problem:
                    p.exit(1,"Пароль панели должен храниться в обычном приватном файле.\n")
                if len(password) < 32 or len(password) > 256:
                    p.exit(1, "Некорректный пароль панели.\n")
                server.panel_auth = b"Basic " + base64.b64encode(b"operator:" + password)
            server.academy = service
            service.recover()
            print(f"AI Academy • http://{args.host}:{server.server_port}",flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
