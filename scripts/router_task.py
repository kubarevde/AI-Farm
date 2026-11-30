"""Local operator CLI. Plan and status never call a model. Step submits one request."""
import argparse
import json
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url",default="http://127.0.0.1:8765")
    commands=parser.add_subparsers(dest="command",required=True)
    create=commands.add_parser("create")
    create.add_argument("spec",type=Path)
    create.add_argument("--id",type=uuid.UUID,required=True)
    for name in ("status","stop","step"):
        cmd=commands.add_parser(name)
        cmd.add_argument("task",type=uuid.UUID)
        if name=="step":
            cmd.add_argument("model")
            cmd.add_argument("position",type=int)
            cmd.add_argument("--id",type=uuid.UUID,required=True)
    args=parser.parse_args()
    url=urlsplit(args.url)
    if url.scheme!="http" or url.hostname not in ("localhost","127.0.0.1","::1") or url.username or url.path not in ("","/") or url.query or url.fragment:
        parser.error("Use the local loopback address or an SSH tunnel.")
    path="/api/tasks"
    data=None
    if args.command=="create":
        data=json.loads(args.spec.read_text())
        data["id"]=str(args.id)
    elif args.command=="status":
        path+="/"+str(args.task)
    else:
        path+="/"+args.command
        data={"task":str(args.task)}
        if args.command=="step":
            data.update(id=str(args.id),model=args.model,position=args.position)
    body=json.dumps(data).encode() if data is not None else None
    request=Request(args.url.rstrip("/")+path,data=body,headers={"Content-Type":"application/json","X-Academy-Request":"manual"})
    client=build_opener(ProxyHandler({}))
    try:
        with client.open(request,timeout=320) as response:
            print(json.dumps(json.load(response),indent=2,ensure_ascii=False))
    except HTTPError as exc:
        parser.exit(1,exc.read().decode()+"\n")


if __name__=="__main__":
    main()
