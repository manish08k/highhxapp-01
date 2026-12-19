"""Expiring grants for a named member. Check identity again for every chunk."""
import os
from base64 import b64encode
from time import time

from .recording_library import file_path

SCHEMA = (
    """CREATE TABLE recording_grants(
      recording TEXT NOT NULL REFERENCES local_recordings(id) ON DELETE CASCADE,
      member TEXT NOT NULL REFERENCES members(id) ON DELETE CASCADE,
      until REAL NOT NULL, PRIMARY KEY(recording, member))""",
    "CREATE INDEX recording_recipient ON recording_grants(member,until)",
)

def manage(db,room,key,data):
    now=time()
    if not isinstance(key,str) or not db.execute("""SELECT 1 FROM local_recordings WHERE
            id=? AND room=? AND deleted=0 AND (expires IS NULL OR expires>?)""",(key,room,now)).fetchone():
        raise ValueError("Recording unavailable.")
    if data["action"]=="recipients":
        return [dict(row) for row in db.execute("""SELECT m.id,m.name,m.role,g.until FROM members m
            LEFT JOIN recording_grants g ON g.recording=? AND g.member=m.id AND g.until>?
            WHERE m.room=? AND (m.expires IS NULL OR m.expires>?)
            AND NOT EXISTS(SELECT 1 FROM provisioned_users u WHERE u.member=m.id AND u.active=0)
            ORDER BY m.name,m.id""",(key,now,room,now))]
    member=data.get("member")
    hours=data.get("hours")
    if not isinstance(member,str) or type(hours)!=int or not 0<=hours<=168 or not db.execute(
            "SELECT 1 FROM members WHERE id=? AND room=?",(member,room)).fetchone():
        raise ValueError("Select a room member and a duration up to one week.")
    if hours:
        db.execute("INSERT OR REPLACE INTO recording_grants VALUES(?,?,?)",(key,member,now+3600*hours))
    else:
        db.execute("DELETE FROM recording_grants WHERE recording=? AND member=?",(key,member))
    db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
        (room,"Workspace owner",f"recording {key} access for {member} set to {hours} hours",now))
    return {"ok":True}


def read(store,db,room,actor,data):
    now=time()
    query="""SELECT r.*,min(g.until,coalesce(r.expires,g.until)) deadline FROM recording_grants g
        JOIN local_recordings r ON r.id=g.recording WHERE g.member=? AND r.room=? AND g.until>?
        AND r.deleted=0 AND (r.expires IS NULL OR r.expires>?)"""
    args=(actor["id"],room,now,now)
    if data["action"]=="shared_recordings":
        return [{k:r[k] for k in ("id","name","size","deadline","digest")}
                for r in db.execute(query+" ORDER BY r.created DESC",args)]
    key,offset=data.get("id"),data.get("offset")
    if not isinstance(key,str) or type(offset)!=int or offset<0:
        raise ValueError("Invalid download range.")
    row=db.execute(query+" AND r.id=?",(*args,key)).fetchone()
    if not row or offset>=row["size"]:
        raise ValueError("Recording unavailable or permission expired.")
    count=min(768*1024,row["size"]-offset)
    try:
        path=file_path(store,row)
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),"rb") as stream:
            if os.fstat(stream.fileno()).st_size!=row["size"]:
                raise ValueError("Recording size changed.")
            stream.seek(offset)
            block=stream.read(count)
    except OSError:
        raise ValueError("Recording unavailable.") from None
    if len(block)!=count:
        raise ValueError("Recording interrupted.")
    if offset==0:
        store.log(db,room,actor["name"],"started recording download "+key)
    return {"content":b64encode(block).decode("ascii")}
