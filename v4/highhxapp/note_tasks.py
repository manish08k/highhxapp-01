"""Bring selected Markdown tasks into Agile without editing the source."""
from hashlib import sha256
import re

from .storage import note_path,split_meta,NOTE_WRITES
from .project_store import ProjectStore,_id

def extract(root,data):
    path=data.get("path")
    if not isinstance(path,str) or len(path)>1000 or any(c in path for c in "[]\n\r"):
        raise ValueError("Choose a linkable Markdown note.")
    with NOTE_WRITES:
        note=note_path(path)
        if not note.is_file() or note.stat().st_size>2000000:
            raise ValueError("Select a local note up to 2 MB.")
        raw=note.read_bytes()
        version=sha256(raw).hexdigest()
        text,_=split_meta(raw.decode("utf-8"))
        entries={}
        fence=None
        for number,line in enumerate(text.splitlines(),1):
            marker=re.match(r"^ {0,3}(`{3,}|~{3,})",line)
            if marker:
                if not fence:
                    fence=marker[1]
                elif marker[1].startswith(fence):
                    fence=None
                continue
            if fence:
                continue
            match=re.match(r"^\s*(?:[-*+]\s+\[ \]|TODO:|Action:)\s+(?:@([\w.-]+)\s+)?(.+)$",line,re.I)
            if match and match[2].strip():
                entries[number]=dict(line=number,title=match[2].strip(),assignee=match[1] or "")
        if data["action"]=="note_tasks":
            return {"version":version,"items":list(entries.values())}
        if version!=data.get("version"):
            raise ValueError("Source changed. Reopen the task list.")
        selected=data.get("lines")
        if not isinstance(selected,list) or not 1<=len(selected)<=100 or any(
                type(i)!=int or i not in entries or len(entries[i]["title"])>180 or len(entries[i]["assignee"])>100
                for i in selected):
            raise ValueError("Choose up to 100 open tasks with titles up to 180 characters.")
        project=_id(data.get("project"))
        store=ProjectStore(root)
        created=0
        with store.transaction() as db:
            store._require(db,"projects",project)
            db.execute("""CREATE TABLE IF NOT EXISTS note_task_links(
                project INTEGER,source TEXT,signature TEXT,task INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
                PRIMARY KEY(project,source,signature))""")
            for index in selected:
                task=entries[index]
                sig=sha256((task["title"]+"\0"+task["assignee"]).encode()).hexdigest()
                key=(project,path,sig)
                if db.execute("SELECT 1 FROM note_task_links WHERE project=? AND source=? AND signature=?",key).fetchone():
                    continue
                new=store._store_task(db,project,dict(title=task["title"],assignee=task["assignee"],
                     labels=["Knowledge"],description=f"[[{path}]] · line {index}"))
                db.execute("INSERT INTO note_task_links VALUES(?,?,?,?)",(*key,new))
                created+=1
        return {"created":created,"existing":len(selected)-created}
