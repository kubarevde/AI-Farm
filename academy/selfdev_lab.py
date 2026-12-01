"""Protected grading fixtures. Expected verdicts never enter the worker or a prompt."""
import hashlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .selfdev_policy import validate


def harness_sha():
    names=("selfdev_lab.py","selfdev_worker.py","selfdev_policy.py","tool_worker.py")
    digests=[hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in names]
    return hashlib.sha256("".join(digests).encode()).hexdigest()


def cases():
    core=[
        (["a","b"],{"ids":["b","a"]},False,"known-regression"),
        (["a","b"],{"ids":["a","b"]},True,"exact"),
        ([],{"ids":[]},True,"empty"),
        (["a"],{"ids":["a","a"]},False,"duplicate"),
        (["a"],{"ids":[True]},False,"invalid"),
        (["a"],None,False,"invalid"),
        (["a"],{"ids":"a"},False,"invalid"),
        (["a"],{"ids":["б"]},False,"unicode"),
        (["a","a","b"],{"ids":["a","b","a"]},False,"repeat-order"),
    ]
    # Exhaustively check small ordered lists without deriving answers from a candidate.
    for length in range(4):
        for expected in itertools.product(("a","б"),repeat=length):
            for actual in (expected,expected[::-1],expected+("a",)):
                core.append((list(expected),{"ids":list(actual)},actual==expected,"exhaustive"))
    return core


def run(source,cancel):
    validate(source)
    if cancel.is_set():
        raise RuntimeError("Проверка остановлена.")
    corpus=cases()
    inputs=[dict(expected=e,answer=a) for e,a,_,_ in corpus]
    job=json.dumps({"source":source,"cases":inputs,"parent":os.getpid()}).encode()
    start=time.monotonic()
    with subprocess.Popen([sys.executable,"-I","-B","-S",str(Path(__file__).with_name("selfdev_worker.py"))],
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          env={"LANG":"C.UTF-8"},cwd="/",close_fds=True) as worker:
        try:
            while not cancel.is_set():
                remaining=3-(time.monotonic()-start)
                if remaining<=0:
                    raise RuntimeError("Превышен лимит времени песочницы.")
                try:
                    raw,_=worker.communicate(job,timeout=min(.1,remaining))
                    break
                except subprocess.TimeoutExpired:
                    job=None
            else:
                raise RuntimeError("Проверка остановлена.")
            if worker.returncode:
                raise RuntimeError("Песочница недоступна либо кандидат нарушил контракт.")
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait()
    output=json.loads(raw)
    if len(output)!=len(corpus):
        raise RuntimeError("Неполный результат песочницы.")
    failed=[i for i,(row,(_,_,truth,_)) in enumerate(zip(output,corpus,strict=True)) if row[0] is not truth]
    return dict(total=len(corpus),passed=len(corpus)-len(failed),failed=failed,
                known_regression_passed=0 not in failed,seconds=round(time.monotonic()-start,4),
                results_sha256=hashlib.sha256(raw).hexdigest())


def compare(base,candidate,cancel):
    before=run(base,cancel)
    after=run(candidate,cancel)
    policy=dict(network=False,filesystem=False,cpu_seconds=1,memory_bytes=96<<20,wall_seconds=3,
                platform="linux/amd64",sandbox="seccomp")
    return dict(before=before,after=after,regressions=sorted(set(after["failed"])-set(before["failed"])),
        accepted=after["passed"]==after["total"],isolation=policy,harness_sha256=harness_sha(),
        corpus_sha256=hashlib.sha256(json.dumps(cases(),ensure_ascii=False).encode()).hexdigest())
