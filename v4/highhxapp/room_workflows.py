"""Owner-managed incoming webhooks and deterministic room automation."""
import hashlib
import sqlite3
from datetime import datetime, timezone
from . import project_channels
import re
import secrets
from time import time
import uuid

from .room_services import field,messages,policy_for,PostingDelay

SCHEMA=(
    """CREATE TABLE room_workflows(
      id TEXT PRIMARY KEY,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
      name TEXT NOT NULL,kind TEXT NOT NULL,pattern TEXT NOT NULL,body TEXT NOT NULL,
      period INTEGER NOT NULL,due INTEGER,secret_hash TEXT UNIQUE,enabled INTEGER NOT NULL,
      version INTEGER NOT NULL DEFAULT 1,last_run REAL,failure TEXT NOT NULL DEFAULT '',
      UNIQUE(room,name))""",
    "CREATE INDEX workflow_timers ON room_workflows(enabled,due)",
    """CREATE TABLE workflow_pending(
      workflow TEXT REFERENCES room_workflows(id) ON DELETE CASCADE,
      message INTEGER REFERENCES messages(id) ON DELETE CASCADE,
      retry REAL NOT NULL DEFAULT 0,PRIMARY KEY(workflow,message))""",
    "CREATE INDEX workflow_ready ON workflow_pending(retry,message)",
    """CREATE TRIGGER workflow_enqueue AFTER INSERT ON messages
        WHEN NEW.author NOT LIKE 'bot-%' AND NEW.body!=''
        BEGIN INSERT INTO workflow_pending(workflow,message)
          SELECT id,NEW.id FROM room_workflows WHERE room=NEW.room AND enabled=1 AND kind='reply'
          AND instr(lower(NEW.body),lower(pattern))>0;
        END""",
)
ACTIONS=("workflows","add_workflow","change_workflow")


def credential():
    token=secrets.token_urlsafe(32)
    return token,hashlib.sha256(token.encode()).hexdigest()


def management(store,db,room,data):
    op=data["action"]
    if op=="workflows":
        return [dict(row) for row in db.execute("""SELECT id,name,kind,pattern,body,period,due,enabled,
            version,last_run,failure,(SELECT count(*) FROM workflow_pending WHERE workflow=w.id) pending
            FROM room_workflows w WHERE room=? ORDER BY name""",(room,))]
    result={}
    if op=="add_workflow":
        label=field(data.get("name"),60)
        if not label.isprintable():raise ValueError("Use a printable bot name.")
        if db.execute("SELECT count(*) FROM room_workflows WHERE room=?",(room,)).fetchone()[0]>=30:
            raise ValueError("This room already has 30 automations.")
        if db.execute("SELECT 1 FROM room_workflows WHERE room=? AND name=?",(room,label)).fetchone():
            raise ValueError("Choose a unique automation name.")
        kind=data.get("kind")
        if kind not in ("webhook","reply","timer","agenda","project"):raise ValueError("Invalid trigger.")
        code=uuid.uuid4().hex
        body=pattern=""
        period=0
        due=secret=None
        if kind=="webhook":
            result["token"],secret=credential()
        else:
            if kind=="project":
                project_digest(store,db,room)
            elif kind!="agenda":
                body=field(data.get("body"),4000)
            if kind=="reply":
                pattern=field(data.get("pattern"),150)
            else:
                due,period=data.get("due"),data.get("period")
                if type(period)!=int or not 5<=period<=525600 or type(due)!=int or not time()<due<time()+366*86400:
                    raise ValueError("Choose a future date within one year and a 5–525600 minute interval.")
        db.execute("""INSERT INTO room_workflows(id,room,name,kind,pattern,body,period,due,secret_hash,enabled)
                      VALUES (?,?,?,?,?,?,?,?,?,1)""",(code,room,label,kind,pattern,body,period,due,secret))
        event="created "+kind
    else:
        code=field(data.get("id"),32)
        row=db.execute("SELECT * FROM room_workflows WHERE room=? AND id=?",(room,code)).fetchone()
        if not row or type(data.get("version"))!=int or data["version"]!=row["version"]:
            raise ValueError("Automation changed. Reload its status.")
        event=data.get("change")
        if event=="remove":
            if policy_for(db,room)["hold"]:raise ValueError("Preservation hold prevents removal.")
            db.execute("DELETE FROM room_workflows WHERE id=?",(code,))
        elif event in ("pause","resume"):
            db.execute("UPDATE room_workflows SET enabled=?,version=version+1,failure='' WHERE id=?",(event=="resume",code))
            if event=="pause":db.execute("DELETE FROM workflow_pending WHERE workflow=?",(code,))
        elif event=="rotate" and row["kind"]=="webhook":
            result["token"],secret=credential()
            db.execute("UPDATE room_workflows SET secret_hash=?,version=version+1 WHERE id=?",(secret,code))
        else:raise ValueError("Invalid automation change.")
    store.log(db,room,"Workspace owner",event+" automation "+code)
    return dict(result,id=code)


def post(db,row,nonce,body,parent=None):
    actor=dict(id="bot-"+row["id"],role="commenter",name="Bot · "+row["name"])
    result=messages(db,row["room"],actor,dict(action="send",body=body,nonce=nonce,parent=parent))
    db.execute("UPDATE room_workflows SET last_run=?,failure='' WHERE id=?",(time(),row["id"]))
    return result


def incoming(db,token,payload):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):raise ValueError()
    row=db.execute("SELECT * FROM room_workflows WHERE enabled=1 AND kind='webhook' AND secret_hash=?",
                   (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    if not row or not isinstance(payload,dict) or set(payload)!={"id","text"}:
        raise ValueError()
    event=field(payload["id"],64)
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]+",event):raise ValueError()
    return post(db,row,"hook-"+event,field(payload["text"],4000))


def project_digest(store,db,room):
    stats=project_channels.progress(store,db,room,False)
    if not stats or "total" not in stats:
        raise ValueError("Link this channel to a project and enable sharing of project totals first.")
    return ("Project update · {completed}/{total} issues complete · "
            "{remaining} story points remaining").format(**stats)


def agenda_digest(db,room,now):
    meetings=db.execute("""SELECT starts,title FROM meeting_schedule
        WHERE room=? AND starts>=? AND starts<? ORDER BY starts,id LIMIT 16""",
        (room,now,now+86400)).fetchall()
    if not meetings:
        return ""
    lines=["Meetings in the next 24 hours (UTC)"]
    for item in meetings[:15]:
        start=datetime.fromtimestamp(item["starts"],timezone.utc)
        lines.append(start.strftime("%Y-%m-%d %H:%M")+" · "+" ".join(item["title"].split())[:180])
    if len(meetings)>15:
        lines.append("More meetings in the room calendar.")
    return "\n".join(lines)


def advance(db,now,store=None):
    timers=db.execute("""SELECT * FROM room_workflows WHERE enabled=1 AND due<=?
                         ORDER BY due LIMIT 50""",(now,)).fetchall()
    for row in timers:
        period=row["period"]*60
        next_run=row["due"]+(int((now-row["due"])//period)+1)*period
        try:
            body=row["body"]
            if row["kind"]=="project":
                if store is None:
                    raise ValueError()
                body=project_digest(store,db,row["room"])
            elif row["kind"]=="agenda":
                body=agenda_digest(db,row["room"],now)
            if body:
                post(db,row,"timer-"+str(row["due"]),body)
            else:
                db.execute("UPDATE room_workflows SET failure='' WHERE id=?",(row["id"],))
        except (sqlite3.OperationalError,OSError):
            db.execute("UPDATE room_workflows SET failure='Source unavailable.' WHERE id=?",(row["id"],))
        except ValueError:
            db.execute("UPDATE room_workflows SET failure='Check room posting and project sharing permissions.' WHERE id=?",(row["id"],))
        db.execute("UPDATE room_workflows SET due=? WHERE id=?",(next_run,row["id"]))
    jobs=db.execute("""SELECT w.*,p.message,m.body original,m.sent FROM workflow_pending p
        JOIN room_workflows w ON w.id=p.workflow JOIN messages m ON m.id=p.message AND m.room=w.room
        WHERE w.enabled=1 AND p.retry<=? ORDER BY p.message LIMIT 100""",(now,)).fetchall()
    for row in jobs:
        key=(row["id"],row["message"])
        if row["original"] and row["pattern"].casefold() in row["original"].casefold() and now-row["sent"]<86400:
            try:
                post(db,row,"reply-"+str(row["message"]),row["body"],row["message"])
            except PostingDelay as exc:
                db.execute("UPDATE workflow_pending SET retry=? WHERE workflow=? AND message=?",(now+exc.seconds,*key))
                continue
            except ValueError:
                db.execute("UPDATE room_workflows SET failure='Reply restricted by room policy.' WHERE id=?",(row["id"],))
        db.execute("DELETE FROM workflow_pending WHERE workflow=? AND message=?",key)
