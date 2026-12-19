"""Room-specific opt-in direct and group conversations."""
import json
from time import time
from uuid import uuid4
from .room_services import field

SCHEMA=(
    """CREATE TABLE direct_directory(room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
       actor TEXT NOT NULL,name TEXT NOT NULL,PRIMARY KEY(room,actor))""",
    """CREATE TABLE direct_threads(id TEXT PRIMARY KEY,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
       roster TEXT NOT NULL,UNIQUE(room,roster))""",
    """CREATE TABLE direct_participants(thread TEXT NOT NULL REFERENCES direct_threads(id) ON DELETE CASCADE,
        actor TEXT NOT NULL,name TEXT NOT NULL,PRIMARY KEY(thread,actor))""",
    "CREATE INDEX direct_member ON direct_participants(actor,thread)",
    """CREATE TABLE direct_posts(id INTEGER PRIMARY KEY AUTOINCREMENT,thread TEXT NOT NULL REFERENCES direct_threads(id)
       ON DELETE CASCADE,actor TEXT NOT NULL,nonce TEXT NOT NULL,body TEXT NOT NULL,sent REAL NOT NULL,
       UNIQUE(thread,actor,nonce))""",
    "CREATE INDEX direct_page ON direct_posts(thread,id)",
    "CREATE INDEX direct_post_limit ON direct_posts(actor,sent)",
    """CREATE TRIGGER direct_revoke AFTER DELETE ON members BEGIN
        DELETE FROM direct_directory WHERE actor=OLD.id; END""",
)
ACTIONS=("direct_directory","direct_opt","direct_open","direct_page","direct_send")


def perform(db,room,actor,data,policy):
    op=data["action"]
    me=actor["id"]
    now=time()
    if actor["role"]=="viewer":
        raise ValueError("Read-only guests cannot use direct conversations.")
    if policy["days"] and not policy["hold"]:
        db.execute("""DELETE FROM direct_posts WHERE thread IN (SELECT id FROM direct_threads WHERE room=?)
                    AND sent<?""",(room,now-86400*policy["days"]))
    if op=="direct_opt":
        if type(data.get("enabled"))!=bool:
            raise ValueError("Invalid directory preference.")
        if data["enabled"]:
            db.execute("INSERT OR REPLACE INTO direct_directory VALUES(?,?,?)",(room,me,actor["name"]))
        else:
            db.execute("DELETE FROM direct_directory WHERE room=? AND actor=?",(room,me))
        return {"ok":True}
    def available():
        return {r["actor"]:r["name"] for r in db.execute("""SELECT d.actor,d.name FROM direct_directory d
          LEFT JOIN members m ON m.id=d.actor WHERE d.room=? AND
          (d.actor='owner' OR (m.role!='viewer' AND (m.expires IS NULL OR m.expires>?)
          AND NOT EXISTS(SELECT 1 FROM provisioned_users u WHERE u.member=d.actor AND u.active=0)))
          AND NOT EXISTS(SELECT 1 FROM message_blocks b WHERE b.room=d.room AND
             ((b.viewer=? AND b.subject=d.actor) OR (b.viewer=d.actor AND b.subject=?)))
          ORDER BY d.name,d.actor""",(room,now,me,me))}
    if op=="direct_directory":
        directory=available()
        enabled=directory.pop(me,None) is not None
        threads={}
        for r in db.execute("""SELECT t.id,p.actor,p.name FROM direct_threads t JOIN direct_participants p
                ON p.thread=t.id JOIN direct_participants mine ON mine.thread=t.id AND mine.actor=?
                WHERE t.room=? AND p.actor!=? ORDER BY p.name""",(me,room,me)):
            threads.setdefault(r["id"],[]).append(r["name"]+" · "+r["actor"][:8])
        return {"enabled":enabled,"people":directory if enabled else {},"threads":threads}
    if op in ("direct_send","direct_open") and policy["announcements"] and actor["role"] not in ("admin","owner"):
        raise ValueError("Announcement-only room.")
    if op=="direct_open":
        others=data.get("members")
        if not isinstance(others,list) or not 1<=len(others)<=15 or not all(isinstance(v,str) for v in others):
            raise ValueError("Select 1 to 15 participants.")
        people=available()
        ids=sorted(set(others+[me]))
        if len(ids)!=len(others)+1 or any(v not in people for v in ids):
            raise ValueError("Participant unavailable.")
        roster=json.dumps(ids)
        old=db.execute("SELECT id FROM direct_threads WHERE room=? AND roster=?",(room,roster)).fetchone()
        if old:
            return {"id":old[0]}
        if db.execute("SELECT count(*) FROM direct_threads WHERE room=?",(room,)).fetchone()[0]>=1000:
            raise ValueError("Room conversation capacity reached.")
        thread=uuid4().hex
        db.execute("INSERT INTO direct_threads VALUES(?,?,?)",(thread,room,roster))
        db.executemany("INSERT INTO direct_participants VALUES(?,?,?)",[(thread,v,people[v]) for v in ids])
        return {"id":thread}
    key=data.get("thread")
    if not isinstance(key,str) or not db.execute("""SELECT 1 FROM direct_threads t JOIN direct_participants p
            ON p.thread=t.id WHERE t.room=? AND t.id=? AND p.actor=?""",(room,key,me)).fetchone():
        raise ValueError("Conversation unavailable.")
    if op=="direct_page":
        before=data.get("before",2**63-1)
        if type(before)!=int or not 0<before<2**63:
            raise ValueError("Invalid page.")
        return [dict(r) for r in db.execute("""SELECT d.id,d.sent,d.body,p.name,d.actor=? mine
           FROM direct_posts d JOIN direct_participants p ON p.thread=d.thread AND p.actor=d.actor
           WHERE d.thread=? AND d.id<? AND NOT EXISTS(SELECT 1 FROM message_blocks b
             WHERE b.room=? AND b.viewer=? AND b.subject=d.actor)
           ORDER BY d.id DESC LIMIT 50""",(me,key,before,room,me))][::-1]
    body=field(data.get("body"),4000)
    nonce=field(data.get("nonce"),80)
    previous=db.execute("SELECT id,body FROM direct_posts WHERE thread=? AND actor=? AND nonce=?",(key,me,nonce)).fetchone()
    if previous:
        if previous["body"]!=body:
            raise ValueError("Message identifier reused.")
        return {"id":previous["id"]}
    people=available()
    if any(r[0] not in people for r in db.execute("SELECT actor FROM direct_participants WHERE thread=?",(key,))):
        raise ValueError("A participant is no longer available. Start a new conversation.")
    recent=db.execute("SELECT sent,body FROM direct_posts WHERE actor=? AND sent>? ORDER BY sent DESC",
                      (me,now-max(60,policy["slow_seconds"],policy["repeat_seconds"]))).fetchall()
    if sum(r["sent"]>now-60 for r in recent)>=60 or any(
            r["sent"]+policy["slow_seconds"]>now or (r["sent"]+policy["repeat_seconds"]>now and
            " ".join(r["body"].split()).casefold()==" ".join(body.split()).casefold()) for r in recent):
        raise ValueError("Direct posting limit reached. Try again later.")
    return {"id":db.execute("INSERT INTO direct_posts(thread,actor,nonce,body,sent) VALUES(?,?,?,?,?)",
                (key,me,nonce,body,now)).lastrowid}
