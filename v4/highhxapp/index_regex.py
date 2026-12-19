"""Isolated regex scan of an already refreshed local search catalog."""
import json
from pathlib import Path
import re
import sqlite3
import sys


def scan(data):
    query=re.compile(data["pattern"],re.IGNORECASE|re.MULTILINE)
    root=Path(data["database"])
    if root.is_symlink():
        raise ValueError()
    db=sqlite3.connect(root.resolve().as_uri()+"?mode=ro",uri=True)
    db.execute("PRAGMA query_only=1")
    output=[]
    offset=data["offset"]
    rows=db.execute("""SELECT f.path,d.title,d.body,f.modified FROM files f JOIN documents d ON f.id=d.rowid
        WHERE (:prefix='' OR substr(f.path,1,length(:prefix)+1)=:prefix||'/')
        AND (:lower IS NULL OR f.modified>=:lower) AND (:upper IS NULL OR f.modified<:upper)
        ORDER BY f.path""",data)
    for path,title,body,mtime in rows:
        attachment=path.startswith("_assets/")
        if data["kind"] not in ("all","attachments" if attachment else "notes") and not (
                attachment and Path(path).suffix.lower()=="."+data["kind"]):
            continue
        text=title+"\n"+body
        found=query.search(text)
        if not found:
            continue
        if offset:
            offset-=1
            continue
        left,right=found.span()
        row=dict(path=path,title=title,mtime=mtime,folder=str(Path(path).parent),
                 excerpt=[text[max(0,left-50):left],text[left:min(left+160,right)],text[right:right+60]])
        if attachment:
            row["attachment"]=Path(path).name
        output.append(row)
        if len(output)>=data["limit"]:
            break
    db.close()
    return output


if __name__=="__main__":
    try:
        if sys.platform!="win32":
            import resource
            resource.setrlimit(resource.RLIMIT_CPU,(2,2))
            if sys.platform=="linux":
                resource.setrlimit(resource.RLIMIT_AS,(384*1024**2,384*1024**2))
        print(json.dumps(scan(json.load(sys.stdin))))
    except (re.error,OverflowError,ValueError,RecursionError,MemoryError,sqlite3.Error):
        sys.exit(2)
