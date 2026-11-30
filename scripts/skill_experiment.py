"""Drive an approved real-model experiment one manual HTTP request at a time."""
import argparse
import json
import sys
import uuid
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url",default="http://127.0.0.1:8765")
    commands=parser.add_subparsers(dest="command",required=True)
    create=commands.add_parser("create")
    create.add_argument("--model",required=True)
    create.add_argument("--tool",required=True,type=int)
    create.add_argument("--project",required=True)
    create.add_argument("--role",choices=("clerk","planner","quality"),default="clerk")
    create.add_argument("--level",type=int,choices=(1,2,3),default=1)
    create.add_argument("--cases",type=int,choices=range(3,11),default=5)
    create.add_argument("--local",action="store_true",help="Explicitly use a real local model")
    report=commands.add_parser("report")
    report.add_argument("series")
    run=commands.add_parser("run")
    run.add_argument("slot")
    run.add_argument("--attempt",type=uuid.UUID,help="New UUID for an intentional retry after interruption")
    args=parser.parse_args()
    target=urlsplit(args.url)
    if target.scheme!="http" or target.hostname not in ("127.0.0.1","localhost","::1") or target.username or target.path not in ("","/"):
        parser.error("Use a loopback address or a local SSH tunnel to the Academy.")
    client=build_opener(ProxyHandler({}))

    def request(path,payload=None):
        req=Request(args.url.rstrip("/")+path)
        if payload is not None:
            req.data=json.dumps(payload).encode()
            req.add_header("Content-Type","application/json")
            req.add_header("X-Academy-Request","manual")
        try:
            with client.open(req,timeout=320) as response:
                return json.load(response)
        except HTTPError as exc:
            raise SystemExit(json.load(exc).get("error",exc.reason)) from None

    state=request("/api/state")
    if args.command=="create":
        model=state["models"].get(args.model,{})
        if model.get("evidence")!="model" or not model.get("enabled") or not model.get("pinned"):
            parser.error("A real, enabled model profile with an explicit revision is required.")
        if not model.get("remote") and not args.local:
            parser.error("The default experiment uses an approved external API.")
        result=request("/api/actions/series",dict(role=args.role,module="revision",level=args.level,size=args.cases,
            models=[args.model],tool_version=args.tool,project=args.project,design="transfer"))
    elif args.command=="report":
        result=next((s for s in state["series"] if s["id"]==args.series and s["tool_version"]),None)
        if result is None:
            parser.error("Tool experiment not found.")
    else:
        matches=[(s,t) for s in state["series"] for t in s["slots"] if t["id"]==args.slot and s["tool_version"]]
        if not matches or any(s["snapshots"][t["model"]]["evidence"]!="model" for s,t in matches):
            parser.error("A tool experiment slot for a real model is required.")
        run_id=args.attempt or uuid.uuid5(uuid.NAMESPACE_URL,"academy-skill-experiment/"+args.slot)
        result=request("/api/runs",dict(id=str(run_id),slot=args.slot))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
