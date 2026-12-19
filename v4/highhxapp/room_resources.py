"""Shared channel resources with optimistic updates and room policy enforcement."""
from time import time
from urllib.parse import urlsplit
from .room_services import field

SCHEMA=(
    """CREATE TABLE channel_resources(
      id INTEGER PRIMARY KEY AUTOINCREMENT,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
      actor TEXT NOT NULL,name TEXT NOT NULL,label TEXT NOT NULL,url TEXT NOT NULL,
      done INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 1,created REAL NOT NULL)""",
    "CREATE INDEX channel_resources_room ON channel_resources(room,id)",
    "CREATE INDEX message_parent ON messages(room,parent,id)",
)
ACTIONS=("resources","resource_add","resource_toggle","resource_delete")


def perform(db,room,actor,data,policy):
    user=actor["id"]
    op=data["action"]
    admin=actor["role"] in ("owner","admin")
    if op=="resources":
        return [dict(row) for row in db.execute("""SELECT id,name,label,url,done,revision,actor=? mine
             FROM channel_resources WHERE room=? AND actor NOT IN
             (SELECT subject FROM message_blocks WHERE room=? AND viewer=?) ORDER BY done,id DESC""",
             (user,room,room,user))]
    if actor["role"]=="viewer" or (policy["announcements"] and not admin):
        raise ValueError("Posting permission required.")
    if op=="resource_add":
        label=field(data.get("label"),180)
        url=data.get("url","")
        if not isinstance(url,str) or len(url)>1500:
            raise ValueError("Invalid bookmark.")
        if url:
            if not admin:
                raise ValueError("Only administrators may add channel bookmarks.")
            parsed=urlsplit(url)
            if (parsed.scheme!="https" or not parsed.hostname or parsed.username is not None or
                    parsed.password is not None or not url.isprintable() or "\\" in url or " " in url):
                raise ValueError("Use a valid HTTPS bookmark without credentials.")
        if db.execute("SELECT count(*) FROM channel_resources WHERE room=?",(room,)).fetchone()[0]>=200:
            raise ValueError("Remove older entries before adding more.")
        key=db.execute("INSERT INTO channel_resources(room,actor,name,label,url,created) VALUES(?,?,?,?,?,?)",
                   (room,user,actor["name"],label,url,time())).lastrowid
    else:
        key=data.get("id")
        if type(key)!=int or not 0<key<2**63 or type(data.get("revision"))!=int:
            raise ValueError("Invalid resource.")
        row=db.execute("""SELECT * FROM channel_resources WHERE id=? AND room=? AND actor NOT IN
                 (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)""",(key,room,room,user)).fetchone()
        if not row or row["revision"]!=data["revision"]:
            raise ValueError("Item changed. Refresh the channel list.")
        if op=="resource_delete":
            if policy["hold"] or not (admin or row["actor"]==user):
                raise ValueError("Removal restricted by role or preservation hold.")
            db.execute("DELETE FROM channel_resources WHERE id=?",(key,))
        else:
            if row["url"] or policy["hold"]:
                raise ValueError("Choose a task outside a preservation hold.")
            db.execute("UPDATE channel_resources SET done=1-done,revision=revision+1 WHERE id=?",(key,))
    db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
               (room,actor["name"],f"{op} #{key}",time()))
    return {"id":key}
