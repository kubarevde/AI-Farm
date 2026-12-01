"""Private, separately backed-up provider key files."""
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from .management import Problem
from .storage import sync_dir

REF=re.compile(r"[a-f0-9]{32}")


def directory(academy):
    path=Path(os.getenv("ACADEMY_SECRETS_DIR") or (academy.path.parent/"provider-secrets"))
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_mode & 0o077:
        raise Problem("Каталог ключей должен быть закрытым каталогом 0700.",503)
    return path


def location(academy,ref):
    if not isinstance(ref,str) or not REF.fullmatch(ref):
        raise Problem("Некорректная ссылка на ключ.",503)
    return directory(academy)/ref


def available(academy,ref):
    if not ref:
        return None
    path=location(academy,ref)
    try:
        mode=path.lstat().st_mode
    except FileNotFoundError:
        return None
    return str(path) if stat.S_ISREG(mode) and not mode&0o077 else None


def write(academy,key):
    if not isinstance(key,str) or not 8<=len(key)<=2048 or any(not 33<=ord(ch)<=126 for ch in key):
        raise Problem("Введите ключ заново без пробелов и переводов строки.")
    ref=uuid4().hex
    path=location(academy,ref)
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
        with os.fdopen(fd,"wb") as file:
            file.write(key.encode("ascii"))
            file.flush()
            os.fsync(file.fileno())
        sync_dir(path.parent)
    except OSError:
        path.unlink(missing_ok=True)
        raise Problem("Ключ не удалось сохранить.",503) from None
    return ref


def remove(academy,ref):
    if ref:
        path=location(academy,ref)
        path.unlink(missing_ok=True)
        sync_dir(path.parent)
