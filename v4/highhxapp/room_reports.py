"""Private workspace moderation. Never add allegations to public activity."""
from time import time
from uuid import uuid4

from .breakouts import seat

SCHEMA=(
    """CREATE TABLE abuse_reports(id TEXT PRIMARY KEY,room TEXT REFERENCES rooms(id) ON DELETE CASCADE,
       reporter TEXT NOT NULL,reported TEXT NOT NULL,kind TEXT NOT NULL,message INTEGER,reason TEXT NOT NULL,
       created REAL NOT NULL,decision TEXT,resolved REAL)""",
    "CREATE INDEX reports_inbox ON abuse_reports(room,resolved,created)",
    "CREATE INDEX reports_rate ON abuse_reports(reporter,created)",
)


def submit(db,calls,room,actor,device,data):
    now=time()
    reporter=actor["id"]
    kind=data.get("kind")
    reason=data.get("reason")
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=1000 or not reason.isprintable():
        raise ValueError("Describe the incident in one line up to 1000 characters.")
    if db.execute("SELECT count(*) FROM abuse_reports WHERE reporter=? AND created>?",
                  (reporter,now-3600)).fetchone()[0]>=10:
        raise ValueError("Hourly report limit reached.")
    message=None
    target=None
    if kind=="message":
        message=data.get("id")
        if type(message) is int and 0<message<2**63:
            row=db.execute("SELECT author FROM messages WHERE id=? AND room=? AND body!=''",
                           (message,room)).fetchone()
            target=row[0] if row else None
    elif kind in ("direct","sfu"):
        channel=seat(db,room,reporter)["channel"]
        peer=data.get("peer")
        subject=data.get("target")
        if not all(isinstance(v,str) and 0<len(v)<=128 for v in (peer,subject)):
            raise ValueError("Select a participant.")
        if kind=="direct":
            from time import monotonic
            peers=calls.rooms.get(channel,{})
            if (peer in peers and subject in peers and peers[peer]["user"]==reporter
                    and peers[peer]["device"]==device and
                    min(peers[peer]["seen"],peers[subject]["seen"])>=monotonic()-15):
                target=peers[subject]["user"]
        else:
            row=db.execute("""SELECT other.member FROM sfu_grants me JOIN sfu_grants other
                  ON me.channel=other.channel AND me.origin=other.origin
                  WHERE me.channel=? AND me.identity=? AND me.member=? AND me.device IS ?
                  AND other.identity=? AND me.revoked=0 AND other.revoked=0""",
                  (channel,peer,reporter,device,subject)).fetchone()
            target=row[0] if row else None
    if not target or target==reporter or target=="owner":
        raise ValueError("Choose another guest in this room. Reports are reviewed by the owner.")
    key=uuid4().hex
    db.execute("""INSERT INTO abuse_reports(id,room,reporter,reported,kind,message,reason,created)
               VALUES(?,?,?,?,?,?,?,?)""",(key,room,reporter,target,kind,message,reason.strip(),now))
    return {"id":key}


def review(db,room,data):
    if data["action"]=="reports":
        return [dict(r) for r in db.execute("""SELECT a.*,m.name FROM abuse_reports a
            LEFT JOIN members m ON a.reported=m.id WHERE a.room=? ORDER BY a.resolved IS NOT NULL,
            a.created DESC LIMIT 100""",(room,))]
    decision=data.get("decision")
    if decision not in ("reviewed","dismissed") or not isinstance(data.get("id"),str):
        raise ValueError("Choose a report and decision.")
    if not db.execute("""UPDATE abuse_reports SET decision=?,resolved=? WHERE room=? AND id=?
                       AND resolved IS NULL""",(decision,time(),room,data["id"])).rowcount:
        raise ValueError("Report unavailable or already resolved.")
    return {"ok":True}
