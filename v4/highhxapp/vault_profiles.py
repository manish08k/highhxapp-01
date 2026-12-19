"""Launch another vault using the existing authenticated HIGHHXAPP server."""

from pathlib import Path
import os
import re
import selectors
import subprocess
import sys
from threading import Lock
from uuid import uuid4

from highhxapp.local_database import LocalDatabase

SCHEMA=(("CREATE TABLE vaults (id TEXT PRIMARY KEY, name TEXT NOT NULL, folder TEXT NOT NULL UNIQUE, layout TEXT NOT NULL)",),)


class VaultProfiles:
    def __init__(self,root):
        self.root=root.resolve()
        self.db=LocalDatabase(root/".highhx-vault-profiles.sqlite3",SCHEMA)
        self.active={}
        self.lock=Lock()

    def close(self):
        with self.lock:
            values=list(self.active.values());self.active.clear()
        for process,_ in values:
            if process.poll() is None:process.terminate()

    def launch(self,row):
        root=row["folder"]
        folder=Path(root)
        if not folder.is_dir() or folder.resolve()!=folder or folder==self.root or folder in self.root.parents or self.root in folder.parents:
            raise ValueError("Vault path changed or disappeared. Edit this profile before opening it.")
        with self.lock:
            active=self.active.get(root)
            if active and active[0].poll() is None:return {"url":active[1],"layout":row["layout"]}
            if sum(process.poll() is None for process,_ in self.active.values())>=6:
                raise ValueError("Close another vault window before launching a new vault.")
            env=dict(os.environ,NOTES_DIR=root,HIGHHX_SECONDARY_VAULT="1")
            for key in ("JOT_TOKEN","JOT_BACKUP_DIR","HIGHHX_COLLAB_BIND","HIGHHX_COLLAB_URL","HIGHHX_PEER_TOKEN"):
                env.pop(key,None)
            env["JOT_BACKUP_DIR"] = str(Path(root)/".highhx-vault-backups")
            launcher=Path(sys.argv[0]).resolve()
            command=[sys.executable,str(launcher),"--serve","--port","0","--parent",str(os.getpid())]
            child=subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,start_new_session=True)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout,selectors.EVENT_READ)
                    if not selector.select(7):raise ValueError("The new vault did not start in time.")
                    url=child.stdout.readline(4096).decode("utf-8").strip()
                if not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/\?jt=[A-Za-z0-9_-]{30,100}",url):
                    raise ValueError("The new vault did not return an authenticated address.")
            except BaseException:
                child.terminate();child.stdout.close()
                raise
            child.stdout.close()
            self.active[root]=(child,url)
            return {"url":url,"layout":row["layout"]}

    def action(self,data):
        action=data.get("action")
        with self.db.transaction() as db:
            if action=="list":
                with self.lock:
                    running={path for path,(child,_) in self.active.items() if child.poll() is None}
                return [dict(row,running=row["folder"] in running) for row in db.execute("SELECT * FROM vaults ORDER BY name")]
            if action=="save":
                if not isinstance(data.get("name"),str) or not isinstance(data.get("folder"),str):
                    raise ValueError("Choose a vault name and folder.")
                name=data["name"].strip()
                path=Path(data["folder"]).expanduser()
                if not name or len(name)>120 or not path.is_absolute() or path.is_symlink() or not path.is_dir():
                    raise ValueError("Choose a name and a separate existing vault folder.")
                folder=path.resolve()
                if folder==self.root or folder in self.root.parents or self.root in folder.parents:
                    raise ValueError("Choose a separate vault folder outside the open vault.")
                layout=data.get("layout","standard")
                if layout not in ("standard","compact","focus"):raise ValueError("Unknown workspace layout.")
                if data.get("id") is not None:
                    previous=db.execute("SELECT folder FROM vaults WHERE id=?",(data["id"],)).fetchone()
                    if not previous:raise ValueError("Profile unavailable.")
                    if str(folder)!=previous["folder"]:
                        with self.lock:
                            active=self.active.get(previous["folder"])
                            if active and active[0].poll() is None:raise ValueError("Stop this vault before changing folders.")
                        if db.execute("SELECT 1 FROM vaults WHERE folder=?",(str(folder),)).fetchone():
                            raise ValueError("A profile already uses this folder.")
                    db.execute("UPDATE vaults SET name=?,folder=?,layout=? WHERE id=?",(name,str(folder),layout,data["id"]))
                    return {"ok":True}
                db.execute("INSERT INTO vaults VALUES (?,?,?,?) ON CONFLICT(folder) DO UPDATE SET name=excluded.name,layout=excluded.layout",
                           (uuid4().hex,name,str(folder),layout))
                return {"ok":True}
            if action=="remove":
                row=db.execute("SELECT folder FROM vaults WHERE id=?",(data["id"],)).fetchone()
                if row:
                    with self.lock:active=self.active.get(row["folder"])
                    if active and active[0].poll() is None:raise ValueError("Close this vault process before removing its profile.")
                db.execute("DELETE FROM vaults WHERE id=?",(data["id"],));return {"ok":True}
            row=db.execute("SELECT * FROM vaults WHERE id=?",(data["id"],)).fetchone()
            if not row:raise ValueError("This vault profile is unavailable.")
        if action=="open":return self.launch(row)
        if action=="close":
            with self.lock:
                active=self.active.pop(row["folder"],None)
            if active and active[0].poll() is None:active[0].terminate()
            return {"ok":True}
        raise ValueError("Unknown workspace action.")
