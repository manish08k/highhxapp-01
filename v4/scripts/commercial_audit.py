"""Reproducible source, route, duplicate, test and requirement inventory. No app data."""
import argparse
import ast
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

from frontend_audit import ROOT, route_inventory

MATRIX=ROOT/"docs/HIGHHX_REQUIREMENTS.csv"
STATUSES={"OPEN","PARTIAL","IMPLEMENTED","ACCEPTED","VERIFIED","BLOCKED"}
SKIP={"vendor","node_modules","build",".gradle","__pycache__",".git","dist",".venv"}
CANDIDATE=re.compile(r"\b(?:TODO|FIXME|NotImplementedError|unimplemented)\b|(?:onclick\s*=|addEventListener\([^,]+,)\s*\(\)\s*=>\s*\{\s*\}")


def inventory():
    files={}
    markers=[]
    signatures=defaultdict(list)
    graph={}
    tests=[]
    roots=("highhxapp","extension","vault-extension","android","scripts","services","tests","benchmarks")
    for path in sorted(p for folder in roots for p in (ROOT/folder).rglob("*") if p.is_file()):
        if path.is_symlink() or SKIP.intersection(path.relative_to(ROOT).parts):
            continue
        if path.suffix not in {".py",".swift",".js",".ts",".java",".kt",".html",".css",".sh",".yml"}:
            continue
        if path.name in {"codemirror.js","livekit-client.umd.js","livekit-client.e2ee.worker.js"}:
            continue
        name=path.relative_to(ROOT).as_posix()
        text=path.read_text()
        files[name]={"sha256":sha256(text.encode()).hexdigest(),"lines":len(text.splitlines())}
        if name.startswith(("highhxapp/","extension/","vault-extension/","android/")):
            markers.extend(f"{name}:{n}" for n,line in enumerate(text.splitlines(),1) if CANDIDATE.search(line))
        if path.suffix!=".py":
            continue
        tree=ast.parse(text,filename=name)
        graph[name]=sorted({node.module or "." for node in ast.walk(tree) if isinstance(node,ast.ImportFrom)})
        for node in ast.walk(tree):
            if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
                continue
            location=f"{name}:{node.lineno} {node.name}"
            if name.startswith("tests/") and node.name.startswith("test_"):
                tests.append(location)
            if not name.startswith("highhxapp/"):
                continue
            if len(node.body)==1 and isinstance(node.body[0],ast.Pass):
                markers.append(location)
            if node.end_lineno-node.lineno>=7:
                key=sha256(ast.dump(ast.Module(body=node.body,type_ignores=[])).encode()).hexdigest()
                signatures[key].append(location)
    backend,frontend=route_inventory()
    return dict(files=files,fromImports=graph,testDefinitions=tests,reviewCandidates=markers,
                duplicateBodies=[rows for rows in signatures.values() if len(rows)>1],
                api={key:dict(server=sorted(backend[key]),client=sorted(frontend[key]))
                     for key in sorted(set(backend)|set(frontend))})


def requirements():
    with MATRIX.open(newline="") as handle:
        rows=list(csv.DictReader(handle))
    if len(rows)!=824 or len({r["ID"] for r in rows})!=len(rows):
        raise ValueError("Expected 824 unique commercial requirements")
    for row in rows:
        if row["Status"] not in STATUSES:
            raise ValueError(row["ID"]+" has unknown status")
        if row["Status"] in ("VERIFIED","ACCEPTED") and any(
                row[field].strip() in ("","Unmapped","None") for field in ("Implementation","Tests","Evidence")):
            raise ValueError(row["ID"]+" lacks acceptance evidence")
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    rows=requirements()
    report=inventory()
    report["counts"]=dict(Counter(row["Status"] for row in rows))
    report["requirements"]=rows
    report["matrixSHA256"]=sha256(MATRIX.read_bytes()).hexdigest()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({key:len(value) for key,value in report.items() if key not in ("matrixSHA256","counts")}))
    print(report["counts"])


if __name__=="__main__":
    main()
