"""Room-scoped durable chat and transient WebRTC rendezvous."""
from hashlib import sha256
from time import monotonic, time

MIGRATION = (
    """CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        author TEXT NOT NULL, name TEXT NOT NULL, nonce TEXT NOT NULL, fingerprint TEXT NOT NULL,
        body TEXT NOT NULL, sent REAL NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
        parent INTEGER REFERENCES messages(id), pinned INTEGER NOT NULL DEFAULT 0,
        UNIQUE(room,author,nonce))""",
    "CREATE INDEX message_order ON messages(room,id)",
    "CREATE INDEX message_rate ON messages(room,author,sent)",
)


def field(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value:
        raise ValueError("Invalid or oversized message field.")
    return value.strip()


POST_LIMITS=(
    "ALTER TABLE room_policy ADD COLUMN slow_seconds INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE room_policy ADD COLUMN repeat_seconds INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE scheduled_posts ADD COLUMN retry_after INTEGER NOT NULL DEFAULT 0",
    "CREATE INDEX post_author_time ON messages(room,author,sent)",
)


class PostingDelay(ValueError):
    def __init__(self,seconds):
        self.seconds=max(1,int(seconds)+1)
        super().__init__(f"Room posting limit. Retry in {self.seconds} seconds.")


def check_delay(db,room,actor,policy,body,now):
    if actor["role"] in ("owner","admin"):
        return
    slow,repeat=policy["slow_seconds"],policy["repeat_seconds"]
    if not (slow or repeat):
        return
    normalized=" ".join(body.split()).casefold()
    for row in db.execute("""SELECT sent,body FROM messages WHERE room=? AND author=?
            AND sent>? ORDER BY sent DESC""",(room,actor["id"],now-max(slow,repeat))):
        wait=slow
        if repeat and " ".join(row["body"].split()).casefold()==normalized:
            wait=max(wait,repeat)
        if row["sent"]+wait>now:
            raise PostingDelay(row["sent"]+wait-now)


def messages(db, room, actor, data, *, scheduled=False):
    action = data["action"]
    author = actor["id"]
    policy = policy_for(db,room)
    if action == "history":
        return history(db,room,author,data)
    if policy["hold"] and action in ("edit_message","delete_message"):
        raise ValueError("Message changes are frozen by a preservation hold.")
    if action=="send" and policy["announcements"] and actor["role"] not in ("owner","admin"):
        raise ValueError("Only administrators can publish announcements.")
    if actor["role"] == "viewer":
        raise ValueError("Read-only room access.")
    if action == "send":
        body = field(data.get("body"), 4000)
        nonce = field(data.get("nonce"), 80)
        if nonce.startswith("scheduled-") and not scheduled:
            raise ValueError("Reserved message identifier.")
        parent = data.get("parent")
        if parent is not None and (type(parent) is not int or not 0 < parent < 2**63 or
                not db.execute("SELECT 1 FROM messages WHERE room=? AND id=? AND author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)", (room,parent,room,author)).fetchone()):
            raise ValueError("Reply target unavailable.")
        fingerprint = sha256(body.encode()).hexdigest()
        previous = db.execute("SELECT * FROM messages WHERE room=? AND author=? AND nonce=?",
                              (room, author, nonce)).fetchone()
        if previous:
            if previous["fingerprint"] != fingerprint or previous["parent"] != parent:
                raise ValueError("Message identifier reused.")
            return {"id": previous["id"]}
        now = time()
        check_delay(db,room,actor,policy,body,now)
        if db.execute("SELECT count(*) FROM messages WHERE room=? AND author=? AND sent>?",
                      (room, author, now-60)).fetchone()[0] >= 60:
            raise ValueError("Message limit reached. Retry in a minute.")
        result = db.execute("""INSERT INTO messages(room,author,name,nonce,fingerprint,body,sent,parent)
                             VALUES (?,?,?,?,?,?,?,?)""", (room,author,actor["name"],nonce,fingerprint,body,now,parent))
        return {"id":result.lastrowid}
    key = data.get("id")
    if type(key) is not int or not 0 < key < 2**63:
        raise ValueError("Invalid message identifier.")
    row = db.execute("SELECT * FROM messages WHERE room=? AND id=?", (room,key)).fetchone()
    if not row or db.execute("SELECT 1 FROM message_blocks WHERE room=? AND viewer=? AND subject=?",(room,author,row["author"])).fetchone() or not row["body"] or row["revision"] != data.get("revision"):
        raise ValueError("Message unavailable or changed. Refresh history.")
    admin = actor["role"] in ("owner","admin")
    if action == "mark":
        mark = data.get("mark")
        if (not isinstance(mark,str) or type(data.get("enabled")) is not bool or
                (mark not in ("save","👍","❤️","🎉","👀","✅") and not db.execute(
                    "SELECT 1 FROM room_emoji WHERE room=? AND code=?",(room,mark)).fetchone())):
            raise ValueError("Invalid message mark.")
        if data["enabled"]:
            db.execute("INSERT OR IGNORE INTO message_marks VALUES (?,?,?)",(key,author,mark))
        else:
            db.execute("DELETE FROM message_marks WHERE message=? AND actor=? AND mark=?",(key,author,mark))
    elif action == "pin" and admin:
        db.execute("UPDATE messages SET pinned=1-pinned, revision=revision+1 WHERE id=?", (key,))
    elif (action == "delete_message" and admin) or (action in ("edit_message","delete_message") and row["author"] == author):
        if action=="edit_message" and db.execute("SELECT 1 FROM polls WHERE message=?",(key,)).fetchone():
            raise ValueError("Poll questions cannot be edited after publication.")
        if action=="delete_message":
            db.execute("DELETE FROM polls WHERE message=?",(key,))
            db.execute("DELETE FROM post_files WHERE message=?",(key,))
            db.execute("DELETE FROM message_marks WHERE message=?",(key,))
        body = field(data.get("body"),4000) if action == "edit_message" else ""
        db.execute("UPDATE messages SET body=?,revision=revision+1,pinned=pinned AND ? WHERE id=?",
                   (body, bool(body), key))
    else:
        raise ValueError("Message change denied.")
    return {"id":key}


from . import recording
from uuid import uuid4 as new_generation

class Calls:
    """Access serialized by CollaborationStore's NOTE_WRITES lock. No SDP on disk."""
    def __init__(self):
        from .meet_access import Lobby
        self.lobby = Lobby()
        self.rooms = {}

    def revoke(self, user):
        self.lobby.revoke(user)
        for peers in self.rooms.values():
            for key in list(peers):
                if peers[key]["user"] == user:
                    del peers[key]

    def logout(self,device):
        for peers in self.rooms.values():
            for key in list(peers):
                if peers[key]["device"]==device:
                    del peers[key]

    def request(self, room, actor, data):
        now = monotonic()
        for rid, peers in list(self.rooms.items()):
            for key in list(peers):
                if peers[key]["seen"] < now - 15:
                    del peers[key]
            if not peers:
                del self.rooms[rid]
        key = field(data.get("peer"), 64)
        action = data["action"]
        peers = self.rooms.get(room, {})
        if action == "call_join" and key not in peers:
            if len(peers) >= 4 or len(self.rooms) >= 100:
                raise ValueError("Call capacity reached.")
            for existing in peers.values():
                existing.pop("request",None)
            peers[key] = {"generation":new_generation().hex,"device":actor.get("device"),"user":actor["id"], "name":actor["name"], "queue":[], "seen":now, "seq":0, "sent":{}}
            self.rooms[room] = peers
        if key not in peers or peers[key]["user"] != actor["id"] or peers[key]["device"]!=actor.get("device"):
            raise ValueError("Call session expired. Rejoin the call.")
        if action == "call_leave":
            del peers[key]
            return {}
        peer = peers[key]
        peer["seen"] = now
        if action=="call_feedback":
            if data.get("control") in ("mute","spotlight","clear"):
                target=field(data.get("target"),64)
                if actor["role"] not in ("admin","owner") or target not in peers:
                    raise ValueError("Host and active participant required.")
                if data["control"]=="mute":
                    if peers[target]["user"]=="owner":
                        raise ValueError("The owner controls their microphone.")
                    peers[target]["mute_id"]=new_generation().hex
                else:
                    for k,p in peers.items():
                        p["spotlight"]=k==target and data["control"]=="spotlight"
            elif type(data.get("raised")) is bool:
                peer["raised"]=data["raised"]
            elif data.get("emoji") in ("👍","👏","❤️","😂"):
                if peer.get("reacted",-10)>now-1:
                    raise ValueError("Wait a second between reactions.")
                peer.update(emoji=data["emoji"],reacted=now)
            else:
                raise ValueError("Invalid call feedback.")
            return {"ok":True}
        if action == "signal":
            target = field(data.get("target"),64)
            kind = data.get("kind")
            if target == key or target not in peers or kind not in ("offer","answer","candidate"):
                raise ValueError("Invalid call destination or signal.")
            if "targetGeneration" in data and data["targetGeneration"]!=peers[target]["generation"]:
                return {"stale":True}
            nonce=data.get("nonce")
            if nonce is not None:
                nonce=field(nonce,64)
                if nonce in peer["sent"]:
                    return {}
            queue = peers[target]["queue"]
            if len(queue)>=100:
                raise ValueError("Call signal queue full.")
            value=field(data.get("value"),32768)
            peers[target]["seq"]+=1
            queue.append({"peer":key,"generation":peer["generation"],"kind":kind,"value":value,"seq":peers[target]["seq"]})
            if nonce is not None:
                peer["sent"][nonce]=True
                if len(peer["sent"])>512:
                    del peer["sent"][next(iter(peer["sent"]))]
            return {}
        if "ack" in data:
            ack=data["ack"]
            if type(ack) is not int or not 0<=ack<=peer["seq"]:
                raise ValueError("Invalid call acknowledgement.")
            signals=peer["queue"]=[s for s in peer["queue"] if s["seq"]>ack and s["peer"] in peers and s["generation"]==peers[s["peer"]]["generation"]]
        else:
            signals, peer["queue"] = peer["queue"], []
        return {"mute_id":peer.get("mute_id"),"spotlight":next((i for i,p in peers.items() if p.get("spotlight")),None),
                "recording":recording.status(peers,key),"peers":[{"id":i,"generation":p["generation"],"name":p["name"],"owner":p["user"]=="owner","raised":p.get("raised",False),"emoji":p.get("emoji") if now-p.get("reacted",-10)<5 else None,"reportable":p["user"] not in ("owner",actor["id"])} for i,p in peers.items() if i!=key],
                "signals":[s for s in signals if s["peer"] in peers and s["generation"]==peers[s["peer"]]["generation"]]}

GOVERNANCE = (
    """CREATE TABLE room_policy(room TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
        days INTEGER NOT NULL, hold INTEGER NOT NULL, announcements INTEGER NOT NULL,
        locked INTEGER NOT NULL, description TEXT NOT NULL)""",
    """CREATE TABLE message_marks(message INTEGER REFERENCES messages(id) ON DELETE CASCADE,
        actor TEXT NOT NULL, mark TEXT NOT NULL, PRIMARY KEY(message,actor,mark))""",
    "CREATE INDEX marks_actor ON message_marks(actor,mark,message)",
    "CREATE INDEX message_age ON messages(room,sent)",
)


def policy_for(db, room):
    row = db.execute("SELECT * FROM room_policy WHERE room=?", (room,)).fetchone()
    return dict(row) if row else dict(days=0,hold=0,announcements=0,locked=0,description="",waiting=0,webinar=0,restrict_share=0,record_mode="hosts",slow_seconds=0,repeat_seconds=0)


def change_policy(db, room, data):
    days = data.get("days")
    flags = [data.get(key) for key in ("hold","announcements","locked")]
    description = data.get("description")
    if (type(days) is not int or not 0 <= days <= 36500 or any(type(x) is not bool for x in flags)
            or not isinstance(description,str) or len(description)>500):
        raise ValueError("Invalid room policy.")
    waiting=data.get("waiting",bool(policy_for(db,room)["waiting"]))
    if type(waiting) is not bool:
        raise ValueError("Invalid waiting room policy.")
    webinar=data.get("webinar",bool(policy_for(db,room)["webinar"]))
    if type(webinar) is not bool:
        raise ValueError("Invalid presenter policy.")
    restrict=data.get("restrict_share",bool(policy_for(db,room)["restrict_share"]))
    if type(restrict) is not bool:
        raise ValueError("Invalid screen sharing policy.")
    mode=data.get("record_mode",policy_for(db,room)["record_mode"])
    if mode not in ("off","owner","hosts"):
        raise ValueError("Invalid recording permission.")
    previous=policy_for(db,room)
    limits=[data.get(k,previous[k]) for k in ("slow_seconds","repeat_seconds")]
    if any(type(n) is not int or not 0<=n<=3600 for n in limits):
        raise ValueError("Choose posting limits from 0 to 3600 seconds.")
    db.execute("""INSERT OR REPLACE INTO room_policy
               (room,days,hold,announcements,locked,description,waiting,webinar,restrict_share,record_mode,slow_seconds,repeat_seconds)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",(room,days,*flags,description,waiting,webinar,restrict,mode,*limits))
    return policy_for(db,room)


def history(db,room,author,data):
    before = data.get("before", 2**63-1)
    query = data.get("query", "")
    if type(before) is not int or not 0 < before < 2**63 or not isinstance(query, str) or len(query)>200:
        raise ValueError("Invalid history filter.")
    where = ["room=?","id<?","author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)"]
    values = [room,before,room,author]
    if data.get("fulltext"):
        from . import message_index
        message_index.restrict(db,data["fulltext"],where,values)
    thread=data.get("thread")
    if thread is not None:
        if type(thread)!=int or not 0<thread<2**63:
            raise ValueError("Invalid thread.")
        where.append("""id IN (WITH RECURSIVE replies(id) AS (
            SELECT id FROM messages WHERE id=? AND room=? AND author NOT IN
              (SELECT subject FROM message_blocks WHERE room=? AND viewer=?)
            UNION SELECT m.id FROM messages m JOIN replies r ON m.parent=r.id
              WHERE m.room=? AND m.author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?))
            SELECT id FROM replies)""")
        values.extend((thread,room,room,author,room,room,author))
    for term in query.split():
        if term=="has:file":
            where.append("id IN (SELECT message FROM post_files)")
        elif term=="has:poll":
            where.append("id IN (SELECT message FROM polls)")
        elif term.startswith("file:"):
            where.append("id IN (SELECT message FROM post_files WHERE instr(lower(name),lower(?))>0)")
            values.append(term[5:])
        elif term=="is:pinned":
            where.append("pinned=1")
        elif term=="is:saved":
            where.append("id IN (SELECT message FROM message_marks WHERE actor=? AND mark='save')")
            values.append(author)
        elif term=="from:me":
            where.append("author=?")
            values.append(author)
        elif term.startswith("from:"):
            where.append("instr(lower(name),lower(?))>0")
            values.append(term[5:])
        elif term.startswith(("before:","after:")):
            from datetime import date, datetime, timezone
            day=date.fromisoformat(term.split(":",1)[1])
            where.append("sent<?" if term.startswith("before:") else "sent>=?")
            values.append(datetime.combine(day,datetime.min.time(),timezone.utc).timestamp())
        else:
            where.append("instr(lower(body),lower(?))>0")
            values.append(term)
    rows=db.execute("""SELECT id,name,body,sent,revision,parent,pinned,author!='owner' AS reportable,author=? AS mine
                       FROM messages WHERE """+" AND ".join(where)+" ORDER BY id DESC LIMIT 50",
                    [author,*values])
    results=[]
    for row in rows:
        marks=db.execute("""SELECT mark,count(*) AS total,max(actor=?) AS mine FROM message_marks
                            WHERE message=? AND (mark!='save' OR actor=?) AND actor NOT IN
                            (SELECT subject FROM message_blocks WHERE room=? AND viewer=?) GROUP BY mark""",
                         (author,row["id"],author,room,author))
        row=dict(row)
        if row["parent"] and db.execute("""SELECT 1 FROM messages m JOIN message_blocks b
                ON m.author=b.subject AND m.room=b.room WHERE m.id=? AND b.viewer=?""",(row["parent"],author)).fetchone():
            row["parent"]=None
        results.append(dict(row,**extras(db,row["id"],author),marks={r["mark"]:[r["total"],r["mine"]] for r in marks}))
    return results[::-1]

MEETINGS = (
    """CREATE TABLE meeting_schedule(id INTEGER PRIMARY KEY AUTOINCREMENT,
        room TEXT REFERENCES rooms(id) ON DELETE CASCADE, title TEXT NOT NULL,
        starts INTEGER NOT NULL, ends INTEGER NOT NULL)""",
    "CREATE INDEX meeting_date ON meeting_schedule(room,ends)",
    """CREATE TABLE attendance(id INTEGER PRIMARY KEY AUTOINCREMENT,
        room TEXT REFERENCES rooms(id) ON DELETE CASCADE, actor TEXT NOT NULL,
        peer TEXT NOT NULL, name TEXT NOT NULL, joined REAL NOT NULL, seen REAL NOT NULL,
        departed REAL, reason TEXT)""",
    "CREATE INDEX attendance_room ON attendance(room,id)",
    "CREATE INDEX attendance_live ON attendance(room,peer) WHERE departed IS NULL",
)


def meetings(db, room, actor, data):
    action=data["action"]
    now=time()
    if action=="agenda":
        return [dict(row) for row in db.execute(
            "SELECT id,title,starts,ends FROM meeting_schedule WHERE room=? AND ends>? ORDER BY starts LIMIT 100",
            (room,now))]
    if actor["role"] not in ("owner","admin"):
        raise ValueError("Meeting management requires a room administrator.")
    if action=="schedule":
        title=field(data.get("title"),150)
        start,duration,count,interval=(data.get(k) for k in ("starts","minutes","count","interval"))
        if (not all(type(v) is int for v in (start,duration,count,interval)) or not now-60<=start<=now+315576000
                or not 1<=duration<=1440 or not 1<=count<=52 or interval not in (1,7,14,28)):
            raise ValueError("Check meeting start, duration and repetition.")
        if db.execute("SELECT count(*) FROM meeting_schedule WHERE room=? AND ends>?",(room,now)).fetchone()[0]+count>100:
            raise ValueError("A room supports 100 upcoming sessions.")
        for index in range(count):
            begin=start+index*interval*86400
            end=begin+duration*60
            if db.execute("SELECT 1 FROM meeting_schedule WHERE room=? AND starts<? AND ends>?",(room,end,begin)).fetchone():
                raise ValueError("A meeting already occupies this time.")
            db.execute("INSERT INTO meeting_schedule(room,title,starts,ends) VALUES(?,?,?,?)",(room,title,begin,end))
        return {"created":count}
    if action=="cancel_meeting":
        key=data.get("id")
        if type(key) is not int or not 0<key<2**63 or not db.execute(
                "DELETE FROM meeting_schedule WHERE room=? AND id=? AND starts>?",(room,key,now)).rowcount:
            raise ValueError("Future session unavailable.")
        return {"cancelled":True}
    if action=="attendance" and data.get("paged") is True:
        cursor=data.get("before",[2**42,1,2**53-1])
        if (not isinstance(cursor,list) or len(cursor)!=3 or type(cursor[0]) not in (int,float)
                or not 0<=cursor[0]<=2**42 or type(cursor[1])!=int or cursor[1] not in (0,1)
                or type(cursor[2])!=int or not 0<cursor[2]<2**53):
            raise ValueError("Invalid attendance cursor.")
        db.execute("UPDATE attendance SET departed=seen,reason='timeout' WHERE room=? AND departed IS NULL AND seen<?",(room,now-15))
        records=db.execute("""SELECT * FROM (
            SELECT id AS seq,0 AS transport,name,joined,seen,departed,reason FROM attendance WHERE room=?
            UNION ALL SELECT rowid,1,name,joined,departed,departed,
              CASE WHEN departed IS NULL THEN 'LiveKit · departure unconfirmed' ELSE 'LiveKit · left' END
            FROM sfu_visits WHERE room=? AND joined IS NOT NULL
            ) WHERE (joined,transport,seq)<(?,?,?) ORDER BY joined DESC,transport DESC,seq DESC LIMIT 201""",
            (room,room,*cursor)).fetchall()
        before=[records[199][key] for key in ("joined","transport","seq")] if len(records)>200 else None
        return dict(visits=[dict(row) for row in records[:200]],before=before)
    if action=="attendance":
        db.execute("UPDATE attendance SET departed=seen,reason='timeout' WHERE room=? AND departed IS NULL AND seen<?",(room,now-15))
        return [dict(row) for row in db.execute(
            """SELECT name,joined,seen,departed,reason FROM attendance WHERE room=?
               UNION ALL SELECT name,joined,coalesce(departed,?),departed,
                 CASE WHEN departed IS NULL THEN 'LiveKit · departure unconfirmed' ELSE 'LiveKit · left' END
               FROM sfu_visits WHERE room=? AND joined IS NOT NULL ORDER BY joined DESC LIMIT 500""",(room,now,room))]


def call_event(db, calls, room, actor, data, channel=None):
    channel=channel or room
    action=data["action"]
    now=time()
    key=field(data.get("peer"),64)
    attendance_key=channel+":"+key if channel!=room else key
    if action=="remove_peer":
        target=calls.rooms.get(channel,{}).get(key)
        delegated=actor.get("cohost") and target and db.execute(
            "SELECT 1 FROM members WHERE id=? AND role!='admin'",(target["user"],)).fetchone()
        if not (actor["role"]=="owner" or delegated) or not target or target["user"]=="owner":
            raise ValueError("Cannot remove this participant.")
        del calls.rooms[channel][key]
        db.execute("UPDATE attendance SET departed=?,reason='removed' WHERE room=? AND peer=? AND departed IS NULL",
                   (now,room,attendance_key))
        return {"removed":True}
    existing=calls.rooms.get(channel,{}).get(key)
    fresh=not existing or existing["seen"]<monotonic()-15
    result=calls.request(channel,actor,data)
    if action=="call_join" and fresh:
        db.execute("UPDATE attendance SET departed=seen,reason='timeout' WHERE room=? AND peer=? AND departed IS NULL",(room,attendance_key))
        db.execute("INSERT INTO attendance(room,actor,peer,name,joined,seen) VALUES(?,?,?,?,?,?)",
                   (room,actor["id"],attendance_key,actor["name"],now,now))
    if action=="call_poll":
        db.execute("UPDATE attendance SET seen=? WHERE room=? AND peer=? AND departed IS NULL",(now,room,attendance_key))
    if action=="call_leave":
        db.execute("UPDATE attendance SET departed=?,reason='left' WHERE room=? AND peer=? AND departed IS NULL",(now,room,attendance_key))
    return result

OUTBOX = (
    """CREATE TABLE scheduled_posts(id INTEGER PRIMARY KEY AUTOINCREMENT,
        room TEXT REFERENCES rooms(id) ON DELETE CASCADE, author TEXT NOT NULL, nonce TEXT NOT NULL,
        body TEXT NOT NULL, due INTEGER NOT NULL, UNIQUE(room,author,nonce))""",
    "CREATE INDEX post_due ON scheduled_posts(room,due)",
)


SCHEDULE_RECOVERY = (
    "ALTER TABLE scheduled_posts ADD COLUMN revision INTEGER NOT NULL DEFAULT 1",
    """CREATE TABLE post_receipts(
        room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        author TEXT NOT NULL,nonce TEXT NOT NULL,post INTEGER NOT NULL,
        result TEXT NOT NULL,processed INTEGER NOT NULL,message INTEGER,
        PRIMARY KEY(room,author,nonce))""",
    "CREATE INDEX recent_post_receipts ON post_receipts(room,author,processed DESC)",
    "CREATE INDEX post_receipt_expiry ON post_receipts(processed)",
)


def finish_post(db,post,result,message=None):
    db.execute("""INSERT INTO post_receipts(room,author,nonce,post,result,processed,message)
               VALUES(?,?,?,?,?,?,?)""",(post["room"],post["author"],post["nonce"],post["id"],
                                         result,int(time()),message))
    db.execute("DELETE FROM scheduled_posts WHERE id=?",(post["id"],))


def outbox(db,room,actor,data):
    action=data["action"]
    author=actor["id"]
    if action=="scheduled":
        pending=[dict(row) for row in db.execute(
            "SELECT id,body,due,retry_after,revision,nonce FROM scheduled_posts WHERE room=? AND author=? ORDER BY due,id",(room,author))]
        if data.get("receipts") is not True:
            return pending
        recent=[dict(row) for row in db.execute("""SELECT post,result,processed,message,nonce
            FROM post_receipts WHERE room=? AND author=? ORDER BY processed DESC,post DESC LIMIT 50""",(room,author))]
        return {"pending":pending,"recent":recent}
    now=time()
    if action in ("unschedule","reschedule"):
        key=data.get("id")
        if type(key) is not int or not 0<key<2**63:
            raise ValueError("Invalid scheduled message.")
        post=db.execute("SELECT * FROM scheduled_posts WHERE id=? AND room=? AND author=?",(key,room,author)).fetchone()
        if not post:
            raise ValueError("Scheduled message unavailable. Refresh delivery history.")
        version=data.get("revision",1 if action=="unschedule" else None)
        if type(version) is not int or version!=post["revision"]:
            raise ValueError("Scheduled message changed on another device. Refresh before editing.")
        if action=="unschedule":
            finish_post(db,post,"Cancelled")
            return {"cancelled":True}
    body=field(data.get("body"),4000)
    due=data.get("due")
    if type(due) is not int:
        raise ValueError("Choose a send time.")
    if action=="schedule_post":
        nonce=field(data.get("nonce"),80)
        receipt=db.execute("SELECT post,result,message FROM post_receipts WHERE room=? AND author=? AND nonce=?",
                           (room,author,nonce)).fetchone()
        if receipt:
            return {"id":receipt["post"],"result":receipt["result"],"message":receipt["message"]}
        existing=db.execute("SELECT * FROM scheduled_posts WHERE room=? AND author=? AND nonce=?",(room,author,nonce)).fetchone()
        if existing:
            if existing["body"]!=body or existing["due"]!=due:
                raise ValueError("Scheduled identifier reused. Refresh before continuing.")
            return {"id":existing["id"]}
    if (not now<due<=now+31557600 or actor["role"]=="viewer" or
            policy_for(db,room)["announcements"] and actor["role"] not in ("admin","owner")):
        raise ValueError("Check posting permission and select a future time within one year.")
    if action=="reschedule":
        db.execute("UPDATE scheduled_posts SET body=?,due=?,retry_after=0,revision=revision+1 WHERE id=?",(body,due,key))
        return {"id":key,"revision":version+1}
    if db.execute("SELECT count(*) FROM scheduled_posts WHERE room=? AND author=?",(room,author)).fetchone()[0]>=50:
        raise ValueError("Up to 50 scheduled messages per person.")
    row=db.execute("INSERT INTO scheduled_posts(room,author,nonce,body,due) VALUES(?,?,?,?,?)",
                   (room,author,nonce,body,due))
    return {"id":row.lastrowid}


def deliver(db,room):
    now=time()
    due=list(db.execute("SELECT * FROM scheduled_posts WHERE room=? AND due<=? AND retry_after<=? ORDER BY due,id LIMIT 100",(room,now,now)))
    for post in due:
        if post["author"]=="owner":
            actor={"id":"owner","role":"owner","name":"Workspace owner"}
        else:
            actor=db.execute("""SELECT m.id,m.role,m.name FROM members m JOIN rooms r ON r.id=m.room
                JOIN rooms target ON target.id=? WHERE m.id=? AND (m.expires IS NULL OR m.expires>?) AND
                (m.room=target.id OR (m.scope='workspace' AND r.space=target.space AND target.private_channel=0))""",
                (room,post["author"],now)).fetchone()
        if actor and actor["role"]!="viewer" and (actor["role"] in ("owner","admin") or not policy_for(db,room)["announcements"]):
            if db.execute("SELECT count(*) FROM messages WHERE room=? AND author=? AND sent>?",
                          (room,actor["id"],now-60)).fetchone()[0]>=60:
                continue
            try:
                sent=messages(db,room,actor,{"action":"send","nonce":"scheduled-"+str(post["id"]),"body":post["body"]},scheduled=True)
                finish_post(db,post,"Delivered",sent["id"])
            except PostingDelay as delay:
                db.execute("UPDATE scheduled_posts SET retry_after=? WHERE id=?",(int(now)+delay.seconds+1,post["id"]))
                continue
        else:
            db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
                       (room,"System","Cancelled scheduled post after permission change",now))
            finish_post(db,post,"Cancelled after permission change")

EXTRAS=(
    """CREATE TABLE post_files(message INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
        name TEXT NOT NULL, content BLOB NOT NULL)""",
    """CREATE TABLE polls(message INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
        choices TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE votes(message INTEGER REFERENCES polls(message) ON DELETE CASCADE,
        voter TEXT NOT NULL, choice INTEGER NOT NULL, PRIMARY KEY(message,voter))""",
)


def post_extra(db,room,actor,data):
    import base64
    import json
    action=data["action"]
    if action in ("post_file","poll"):
        if actor["role"]=="viewer":
            raise ValueError("Read-only room access.")
        request={"action":"send","body":data.get("body"),"nonce":data.get("nonce")}
        nonce=field(request["nonce"],80)
        if db.execute("SELECT 1 FROM messages WHERE room=? AND author=? AND nonce=?",(room,actor["id"],nonce)).fetchone():
            raise ValueError("Post already submitted. Refresh the conversation.")
        result=messages(db,room,actor,request)
        if action=="post_file":
            name=field(data.get("name"),120)
            if any(c in name for c in ("/","\\",":")) or name.startswith(".") or not name.isprintable():
                raise ValueError("Invalid filename.")
            content=base64.b64decode(field(data.get("content"),1000000),validate=True)
            used=db.execute("""SELECT coalesce(sum(length(content)),0) FROM post_files
                JOIN messages ON message=id WHERE room=?""",(room,)).fetchone()[0]
            if not content or len(content)>750000 or used+len(content)>64*1024**2:
                raise ValueError("Chat files are limited to 750 KB each and 64 MiB per room.")
            db.execute("INSERT INTO post_files VALUES(?,?,?)",(result["id"],name,content))
        else:
            choices=data.get("choices")
            if not isinstance(choices,list) or not 2<=len(choices)<=10:
                raise ValueError("Enter 2–10 choices.")
            choices=[field(choice,100) for choice in choices]
            if len(set(choices))!=len(choices):
                raise ValueError("Use distinct choices.")
            db.execute("INSERT INTO polls(message,choices) VALUES(?,?)",(result["id"],json.dumps(choices)))
        return result
    key=data.get("id")
    if type(key) is not int or not 0<key<2**63:
        raise ValueError("Invalid message.")
    row=db.execute("SELECT * FROM messages WHERE room=? AND id=? AND body!=''",(room,key)).fetchone()
    if not row or db.execute("SELECT 1 FROM message_blocks WHERE room=? AND viewer=? AND subject=?",
                             (room,actor["id"],row["author"])).fetchone():
        raise ValueError("Post unavailable.")
    if action=="fetch_post_file":
        file=db.execute("SELECT * FROM post_files WHERE message=? AND length(content)<=750000",(key,)).fetchone()
        if not file:
            raise ValueError("File unavailable.")
        return {"name":file["name"],"content":base64.b64encode(file["content"]).decode()}
    poll=db.execute("SELECT * FROM polls WHERE message=?",(key,)).fetchone()
    if not poll or poll["closed"]:
        raise ValueError("No open poll.")
    if action=="close_poll":
        if actor["role"] not in ("owner","admin") and actor["id"]!=row["author"]:
            raise ValueError("Only the creator or an administrator may close a poll.")
        db.execute("UPDATE polls SET closed=1 WHERE message=?",(key,))
    elif action=="withdraw_vote":
        db.execute("DELETE FROM votes WHERE message=? AND voter=?",(key,actor["id"]))
    elif action=="vote":
        choice=data.get("choice")
        if type(choice) is not int or not 0<=choice<len(json.loads(poll["choices"])):
            raise ValueError("Invalid vote.")
        db.execute("INSERT OR REPLACE INTO votes VALUES(?,?,?)",(key,actor["id"],choice))
    return {"id":key}


def extras(db,key,author):
    import json
    result={}
    file=db.execute("SELECT name,length(content) AS bytes FROM post_files WHERE message=?",(key,)).fetchone()
    if file:
        result["attachment"]=dict(file)
    poll=db.execute("SELECT * FROM polls WHERE message=?",(key,)).fetchone()
    if poll:
        choices=json.loads(poll["choices"])
        counts=[0]*len(choices)
        selected=None
        for row in db.execute("SELECT choice,count(*) AS total,max(voter=?) AS mine FROM votes WHERE message=? GROUP BY choice",(author,key)):
            counts[row["choice"]]=row["total"]
            if row["mine"]:
                selected=row["choice"]
        result["poll"]=dict(choices=choices,counts=counts,selected=selected,closed=poll["closed"])
    return result
