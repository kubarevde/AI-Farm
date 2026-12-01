"""Build a deployable ZIP from tracked files and a prebuilt image."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

RELEASES={"0.8.2":"advanced-environment","0.8.3":"advanced-workspace","0.8.4":"advanced-orchestration","0.8.5":"universal-api-manager","0.8.6":"academy-control-center","0.8.7":"user-experience","0.8.8":"integration-security-audit"}
IMAGE="ai-academy-linux-amd64.tar.gz"
SECRET=re.compile(rb'-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|(?:sk-|ghp_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}')


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def package(output,version):
    release=f"ai-farm-{version}-{RELEASES[version]}.zip"
    root=Path(__file__).resolve().parents[1]
    names=subprocess.check_output(["git","ls-files","-z"],cwd=root).decode().split("\0")
    paths={name:root/name for name in names if name}
    paths[IMAGE]=output/IMAGE
    for name,path in paths.items():
        if (path.is_symlink() or not path.is_file() or name in (".env",".panel-password")
                or name.endswith((".key",".pem",".sqlite3",".pyc",".db"))):
            raise ValueError(f"Unpackaged file: {name}")
        if name!=IMAGE and SECRET.search(path.read_bytes()):
            raise ValueError(f"Secret-like text in {name}")
    manifest="".join(f"{digest(path)}  {name}\n" for name,path in sorted(paths.items()))
    target=output/release
    with ZipFile(target,"x") as archive:
        for name,path in sorted(paths.items()):
            archive.write(path,"ai-academy/"+name,compress_type=ZIP_STORED if name==IMAGE else ZIP_DEFLATED)
        archive.writestr("ai-academy/SHA256SUMS",manifest)
    with ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise ValueError("Invalid archive")
    (output/(release+".sha256")).write_text(f"{digest(target)}  {release}\n")
    return target


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path,help="Existing directory with the prebuilt image archive")
    parser.add_argument("--version",choices=RELEASES,default="0.8.8")
    args=parser.parse_args()
    print(package(args.output,args.version))
