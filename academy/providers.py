"""Адаптеры принимают только данные учебного задания. Один вызов без повторов."""
import json
import os
import subprocess
import time
import hashlib
import ipaddress
import stat
from pathlib import Path
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import adapters, admission, spending
from .curriculum import LESSONS, assignment, solve


def configurations():
    if os.getenv("ACADEMY_API_KEY"):
        raise ValueError("Перенесите ключ в ACADEMY_API_KEY_FILE.")
    entries = json.loads(os.getenv("ACADEMY_PROVIDERS") or "{}")
    if not isinstance(entries,dict) or "simulator" in entries or "api" in entries:
        raise ValueError("Проверьте реестр ACADEMY_PROVIDERS.")
    url, model = os.getenv("ACADEMY_API_URL"), os.getenv("ACADEMY_MODEL")
    if bool(url) != bool(model):
        raise ValueError("Укажите вместе ACADEMY_API_URL и ACADEMY_MODEL.")
    if url:
        entries["api"] = dict(url=url,model=model, key_file=os.getenv("ACADEMY_API_KEY_FILE") or None,
                              **{f:int(os.environ["ACADEMY_"+f.upper()]) for f in spending.FIELDS if os.getenv("ACADEMY_"+f.upper())},
                              approved=os.getenv("ACADEMY_API_APPROVED")=="1")
    from . import router
    for name,c in entries.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}",name) or not isinstance(c,dict):
            raise ValueError("Некорректная запись провайдера.")
        parts = urlsplit(c["url"])
        local = parts.hostname in ("127.0.0.1","localhost","::1")
        if c.get("local_server") is True and not local:
            try:
                addr=ipaddress.ip_address(parts.hostname)
                local=addr.is_private and not (addr.is_unspecified or addr.is_multicast or addr.is_link_local)
            except ValueError:
                local=parts.hostname=="host.docker.internal"
            if not local:
                raise ValueError("Для local_server требуется локальный адрес.")
        hours=c.get("local_hours",[8,22])
        if not isinstance(hours,list) or len(hours)!=2 or any(type(h) is not int for h in hours) or not 0<=hours[0]<hours[1]<=24 or (not local and hours!=[8,22]):
            raise ValueError("Проверьте окно ручных локальных занятий.")
        c["hours"]=hours
        if parts.scheme not in ("http","https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("Проверьте адрес API.")
        if not local and parts.scheme!="https":
            raise ValueError("Для удалённого API требуется HTTPS.")
        if not isinstance(c.get("model"),str) or not c["model"].strip():
            raise ValueError("Требуется идентификатор модели.")
        if "key_env" in c:
            raise ValueError("Перенесите ключ из key_env в key_file.")
        adapters.configure(c)
        router.configure(c)
        admission.configure(c)
        if c.get("key_file") is not None and (not isinstance(c["key_file"],str) or not Path(c["key_file"]).is_absolute()):
            raise ValueError("key_file должен быть абсолютным путём к файлу секрета.")
        c["enabled"] = spending.configure(c,local)
        c["source"] = hashlib.sha256((c["url"]+"\n"+c["model"]).encode()).hexdigest()
        for field, upper in (("daily",100000000),("output",8192),("timeout",300),("interval",86400)):
            if field in c and (type(c[field]) is not int or not 1 <= c[field] <= upper):
                raise ValueError(f"Проверьте ограничение {field} для {name}.")
    ceilings = {profile["daily_usd_micro"] for profile in entries.values()
                if profile["enabled"] and profile["metered_remote"]}
    if len(ceilings) > 1:
        raise ValueError("Единый дневной денежный лимит должен совпадать у всех разрешённых удалённых API.")
    return entries


def registry(config):
    models = {"simulator":{"label":"Учебный имитатор","kind":"simulator","enabled":True,"capabilities":["JSON","Учебные сценарии"]}}
    for name,c in config.items():
        models[name] = dict(label=c["model"],kind="chat-completions",enabled=c["enabled"],capabilities=["Текст","Chat Completions"])
    models["simulator"].update(model_roles=list(adapters.ROLES),revision="simulator/3",evidence="simulator",cost_rank=None)
    for name,c in config.items():
        models[name].update(kind=c["protocol"],revision=c["revision"],model_roles=c["model_roles"],
                            scenarios=c["scenarios"],remote=bool(c.get("managed") or c["metered_remote"]),pinned=c["pinned"],hours=c["hours"],context=c.get("context"),generation=c["generation"],cost_rank=c.get("cost_rank"),evidence=c["evidence"],capabilities=["JSON",c["protocol"]])
    return models


def messages(role, data, skill, memory=(), correction=None, goal=None, job_role="executor",*,handoff=None):
    system = ('Ты проходишь учебное задание. Верни только JSON-объект с полями ids (массив строк) и method '
              '(краткая инструкция для следующего набора, без конкретных ID, до 800 символов).')
    system+=" "+adapters.DUTIES[job_role]
    prompt = {"role": LESSONS[role][0], "assignment": assignment(role,data), "input": data, "prior_method": skill}
    prompt.update(model_role=job_role, verified_memory=list(memory), correction=correction, learning_goal=goal)
    if handoff is not None:
        prompt["verified_handoff"]=handoff
    return [{"role": "system", "content": system}, {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_payload(config,messages,output):
    route,payload=adapters.encode(config,messages,output)
    return route,json.dumps(payload).encode()


def call(job):
    if job["model"] == "simulator":
        if job.get("workspace_fixture") is not None:
            return {"answer":job["workspace_fixture"],"usage":0}
        if job.get("selfdev_base") is not None:
            from .selfdev import simulator
            return {"answer":simulator(job["selfdev_base"]),"usage":0}
        if job.get("factory_design"):
            from .factory import TEMPLATE
            return {"answer":TEMPLATE,"usage":0}
        return {"answer": {"ids": solve(job["role"], job["data"]), "method": assignment(job["role"],job["data"])}, "usage": 0}
    if job.get("catalog"):
        from .managed_transport import exchange
        return exchange(job["config"]["url"],"/models","GET",job["api_key"],None,job["timeout"],512*1024)
    route,body=request_payload(job["config"],job["messages"],job["output_limit"])
    if job.get("wire_hash") and hashlib.sha256(body).hexdigest()!=job["wire_hash"]:
        raise ValueError("Wire payload does not match the approved request")
    headers={"Content-Type":"application/json"}
    key=job.get("api_key")
    if job["config"].get("managed"):
        from .managed_transport import exchange
        try:
            packet=exchange(job["config"]["url"],route,"POST",key,body,job["timeout"],256000)
        except ValueError:
            raise ProtocolError("invalid_response") from None
        if not isinstance(packet,dict) or packet.get("model")!=job["config"]["model"]:
            raise ProtocolError("response_model_mismatch")
    else:
        if key:
            headers["Authorization"]="Bearer "+key
        request=urllib.request.Request(job["config"]["url"].rstrip("/")+route,data=body,headers=headers)
        with urllib.request.build_opener(NoRedirect).open(request,timeout=job["timeout"]) as response:
            raw=response.read(256001)
        if len(raw)>256000:
            raise ValueError("response size")
        packet=json.loads(raw)
    usage = None
    try:
        content,usage=adapters.decode(job["config"]["protocol"],packet)
        answer=json.loads(content)
        json.dumps(answer,ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        if job["config"].get("managed"):
            raise ProtocolError("invalid_response") from None
        answer = {}
    return {"answer": answer, "usage": usage if type(usage) is int and 0 <= usage <= 1000000000 else None}


class ProtocolError(RuntimeError):
    def __init__(self,code):
        super().__init__("Провайдер вернул несовместимый ответ.")
        self.code=code


class Unavailable(RuntimeError):
    def __init__(self, status, delay):
        super().__init__(f"Провайдер вернул HTTP {status}.")
        self.status, self.delay = status, delay


def retry_delay(header):
    try:
        return max(1,int(header))
    except (ValueError,TypeError):
        try:
            return max(1,int((parsedate_to_datetime(header)-datetime.now(timezone.utc)).total_seconds())+1)
        except (ValueError,TypeError,OverflowError):
            return 60


def read_secret(file):
    try:
        fd=os.open(file,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as secret:
            meta=os.fstat(secret.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_mode & 0o077:
                raise ValueError("permissions")
            key=secret.read(8193).decode().strip()
        if not key or len(key)>8192 or any(not 33<=ord(ch)<=126 for ch in key):
            raise ValueError("secret")
        return key
    except (OSError,ValueError):
        raise RuntimeError("Файл ключа недоступен. Проверьте владельца и права 0400/0600.") from None


def invoke(job):
    cancel = job.pop("cancel")
    if cancel.is_set():
        raise RuntimeError("Запуск остановлен оператором.")
    job["parent"] = os.getpid()
    deadline = time.monotonic()+job["timeout"]
    allowed = {"PATH","LANG","LC_ALL","PYTHONDONTWRITEBYTECODE","SYSTEMROOT"}
    if job["model"]!="simulator":
        if not job["config"].get("managed"):
            allowed.update({"http_proxy","HTTP_PROXY","https_proxy","HTTPS_PROXY","no_proxy","NO_PROXY","SSL_CERT_FILE","SSL_CERT_DIR"})
        file=job["config"].get("key_file")
        if file:
            job["api_key"]=read_secret(file)
    environment = {name:value for name,value in os.environ.items() if name in allowed}
    with subprocess.Popen([sys.executable,"-m","academy.providers"],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,env=environment) as worker:
        data = json.dumps(job)
        try:
            while not cancel.is_set():
                remaining = deadline-time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("Модель не ответила в пределах времени сессии.")
                try:
                    raw,_ = worker.communicate(data,timeout=min(.1,remaining))
                    if worker.returncode:
                        raise RuntimeError("Не удалось получить корректный ответ провайдера.")
                    reply = json.loads(raw)
                    if isinstance(reply,dict) and "_provider_problem" in reply:
                        raise ProtocolError(reply["_provider_problem"])
                    if isinstance(reply,dict) and "_provider_http" in reply:
                        raise Unavailable(reply["_provider_http"],reply["delay"])
                    return reply["result"]
                except subprocess.TimeoutExpired:
                    data = None
            raise RuntimeError("Запуск остановлен оператором.")
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait()


if __name__ == "__main__":
    try:
        import ctypes
        import signal
        job = json.load(sys.stdin)
        if sys.platform.startswith("linux"):
            if ctypes.CDLL(None).prctl(1,signal.SIGKILL,0,0,0) != 0 or os.getppid()!=job["parent"]:
                sys.exit(1)
        print(json.dumps({"result":call(job)}))
    except urllib.error.HTTPError as exc:
        print(json.dumps({"_provider_http":exc.code,"delay":retry_delay(exc.headers.get("Retry-After"))}))
    except ProtocolError as exc:
        print(json.dumps({"_provider_problem":exc.code}))
    except Exception:
        sys.exit(1)
