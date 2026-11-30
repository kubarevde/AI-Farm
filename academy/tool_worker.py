"""Trusted interpreter for a closed text-comparison language."""
import ctypes
import json
import os
import resource
import signal
import sys
from collections import Counter


def isolate(parent):
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise RuntimeError("Skill sandbox requires Linux amd64")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
        raise RuntimeError("Parent process unavailable")
    for kind, limit in ((resource.RLIMIT_CPU, 1), (resource.RLIMIT_AS, 96 << 20),
                        (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NOFILE, 3)):
        resource.setrlimit(kind, (limit, limit))
    # seccomp_data: compare architecture, then syscall number. Unknown syscalls kill
    # the single worker. Inherited descriptors are only stdin, stdout and /dev/null.
    class Filter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                    ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint32)]
    class Program(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ushort), ("filters", ctypes.POINTER(Filter))]
    kill = 0x80000000
    rules = [(0x20,0,0,4),(0x15,1,0,0xC000003E),(6,0,0,kill),(0x20,0,0,0)]
    # write, mmap, munmap, brk, mremap, exit, exit_group, rt_sigreturn.
    for number in (1, 9, 11, 12, 25, 60, 231, 15):
        rules.extend([(0x15,0,1,number),(6,0,0,0x7FFF0000)])
    rules.append((6,0,0,kill))
    filters = (Filter * len(rules))(*(Filter(*rule) for rule in rules))
    program = Program(len(filters), filters)
    if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.byref(program), 0, 0):
        raise RuntimeError("Cannot install isolation")


def validate(code):
    if not isinstance(code,dict) or set(code)!={"language","split","delta"} or code["language"]!="line-delta/v1":
        raise ValueError("Ожидается программа line-delta/v1 с полями split и delta.")
    if code["split"] not in ("universal","lf") or code["delta"] not in ("multiset","set"):
        raise ValueError("Неизвестная инструкция программы.")


def execute(code, cases):
    validate(code)
    output=[]
    for case in cases:
        before,after=(case[k].splitlines() if code["split"]=="universal" else case[k].split("\n") for k in ("before","after"))
        if code["delta"]=="set":
            before,after=set(before),set(after)
        old,new=Counter(before),Counter(after)
        output.append({"added":sum((new-old).values()),"removed":sum((old-new).values())})
    return output


if __name__=="__main__":
    packet=json.load(sys.stdin)
    isolate(packet["parent"])
    os.write(1,json.dumps(execute(packet["code"],packet["cases"])).encode())
    os._exit(0)
