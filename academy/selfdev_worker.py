"""Trusted entry point. Candidate bytecode starts only after seccomp is installed."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from selfdev_policy import BUILTINS, validate
from tool_worker import isolate


def main():
    packet=json.load(sys.stdin)
    tree=validate(packet["source"])
    code=compile(tree,"<experimental-grade>","exec",dont_inherit=True)
    isolate(packet["parent"])
    namespace={"__builtins__":BUILTINS}
    exec(code,namespace)
    results=[]
    for case in packet["cases"]:
        result=namespace["grade"](case["expected"],case["answer"])
        if (type(result) is not tuple or len(result)!=2 or type(result[0]) is not bool
            or type(result[1]) is not str or len(result[1])>1200):
            os._exit(2)
        results.append(result)
    os.write(1,json.dumps(results,ensure_ascii=True).encode())
    os._exit(0)


if __name__=="__main__":
    main()
