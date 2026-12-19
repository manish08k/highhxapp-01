"""Member-specific read cursors and room notification policy."""
from time import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re
from .room_services import history

SCHEMA=(
    """CREATE TABLE inbox(room TEXT REFERENCES rooms(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0, receipts INTEGER NOT NULL DEFAULT 0,
        mode TEXT NOT NULL DEFAULT 'all', keywords TEXT NOT NULL DEFAULT '', quiet_until INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(room,actor))""",
    """CREATE TRIGGER forget_inbox AFTER DELETE ON members BEGIN DELETE FROM inbox WHERE actor=OLD.id; END""",
)


SCHEDULE=(
    "ALTER TABLE inbox ADD COLUMN quiet_start TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE inbox ADD COLUMN quiet_end TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE inbox ADD COLUMN zone TEXT NOT NULL DEFAULT 'UTC'",
)


def quiet_now(start,end,zone,now):
    if not isinstance(zone,str) or not 1<=len(zone)<=80 or not re.fullmatch(r"[A-Za-z0-9_+/-]+",zone):
        raise ValueError("Invalid time zone.")
    try:
        clock=datetime.fromtimestamp(now,ZoneInfo(zone)).strftime("%H:%M")
    except (ZoneInfoNotFoundError,ValueError):
        raise ValueError("Choose an installed IANA time zone.") from None
    if start==end=="":
        return False
    if start==end or not all(isinstance(v,str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",v) for v in (start,end)):
        raise ValueError("Set two different quiet times or clear both.")
    return start<=clock<end if start<end else clock>=start or clock<end


def apply(db,room,actor,data):
    key=(room,actor["id"])
    db.execute("INSERT OR IGNORE INTO inbox(room,actor) VALUES(?,?)",key)
    action=data["action"]
    if action=="preferences":
        mode=data.get("mode")
        quiet=data.get("quiet_until")
        keywords=data.get("keywords")
        receipts=data.get("receipts")
        if (mode not in ("all","mentions","mute") or type(quiet) is not int or not 0<=quiet<=time()+366*86400
                or not isinstance(keywords,str) or len(keywords)>250 or type(receipts) is not bool):
            raise ValueError("Check alert settings.")
        if any(field in data for field in ("quiet_start","quiet_end","zone")):
            schedule=(data.get("quiet_start"),data.get("quiet_end"),data.get("zone"))
            quiet_now(*schedule,time())
            db.execute("UPDATE inbox SET quiet_start=?,quiet_end=?,zone=? WHERE room=? AND actor=?",(*schedule,*key))
        db.execute("UPDATE inbox SET receipts=?,mode=?,keywords=?,quiet_until=? WHERE room=? AND actor=?",
                   (receipts,mode,keywords,quiet,*key))
    if action=="mark_read":
        cursor=data.get("cursor")
        if type(cursor) is not int or not 0<cursor<2**63 or not db.execute(
                "SELECT 1 FROM messages WHERE room=? AND id=? AND author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)",(room,cursor,*key)).fetchone():
            raise ValueError("Invalid read position.")
        db.execute("UPDATE inbox SET cursor=max(cursor,?) WHERE room=? AND actor=?",(cursor,*key))
    pref=dict(db.execute("SELECT cursor,receipts,mode,keywords,quiet_until,quiet_start,quiet_end,zone FROM inbox WHERE room=? AND actor=?",key).fetchone())
    if action!="feed":
        return pref
    rows=history(db,room,actor["id"],data)
    unread=db.execute("""SELECT count(*),max(id) FROM messages WHERE room=? AND author!=? AND id>? AND body!='' AND author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)""",
                      (*key,pref["cursor"],*key)).fetchone()
    public=[r[0] for r in db.execute("SELECT cursor FROM inbox WHERE room=? AND actor!=? AND receipts=1 AND actor NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)",(*key,*key))]
    for row in rows:
        if row["mine"]:
            row["seen"]=sum(pos>=row["id"] for pos in public)
    alert=None
    if unread[0] and pref["mode"]!="mute" and pref["quiet_until"]<=time() and not quiet_now(pref["quiet_start"],pref["quiet_end"],pref["zone"],time()):
        if pref["mode"]=="all":
            alert=unread[1]
        else:
            terms=["@"+actor["name"].casefold()]+[k.strip().casefold() for k in pref["keywords"].split(",") if k.strip()]
            for mid,body in db.execute("SELECT id,body FROM messages WHERE room=? AND author!=? AND id>? AND author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?) ORDER BY id DESC LIMIT 100",
                                       (*key,pref["cursor"],*key)):
                if any(term in body.casefold() for term in terms):
                    alert=mid
                    break
    blocked=[dict(r) for r in db.execute("SELECT id,name FROM message_blocks WHERE room=? AND viewer=? ORDER BY name",key)]
    return {"blocked":blocked,"rows":rows,"unread":unread[0],"alert":alert,"preferences":pref}


BLOCKS=(
    """CREATE TABLE message_blocks(id TEXT PRIMARY KEY,room TEXT REFERENCES rooms(id) ON DELETE CASCADE,
       viewer TEXT REFERENCES members(id) ON DELETE CASCADE,subject TEXT NOT NULL,name TEXT NOT NULL,
       UNIQUE(room,viewer,subject))""",
)


def block(db,room,actor,data):
    from uuid import uuid4
    viewer=actor["id"]
    if actor["role"]=="owner":
        raise ValueError("Use membership controls for workspace moderation.")
    key=data.get("id")
    if data["action"]=="unblock_sender":
        if not isinstance(key,str) or not db.execute(
                "DELETE FROM message_blocks WHERE room=? AND viewer=? AND id=?",(room,viewer,key)).rowcount:
            raise ValueError("Block unavailable.")
    else:
        if type(key) is not int or not 0<key<2**63:
            raise ValueError("Choose a message.")
        row=db.execute("SELECT author,name FROM messages WHERE room=? AND id=? AND body!=''",(room,key)).fetchone()
        if not row or row["author"] in ("owner",viewer):
            raise ValueError("Choose a message from another guest.")
        db.execute("INSERT OR IGNORE INTO message_blocks VALUES(?,?,?,?,?)",
                   (uuid4().hex,room,viewer,row["author"],row["name"]))
    return {"ok":True}
