"""Explicit owner imports only. Never serve meeting files through shared assets."""
import hashlib
from . import speaker_activity
import os
from pathlib import Path
import re
import tempfile
from time import time
from uuid import uuid4

SCHEMA=(
    """CREATE TABLE local_recordings(id TEXT PRIMARY KEY,room TEXT NOT NULL,
       name TEXT NOT NULL,created REAL NOT NULL,expires REAL,size INTEGER NOT NULL,
       digest TEXT NOT NULL,deleted INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX recording_room ON local_recordings(room,created)",
    "CREATE INDEX recording_retention ON local_recordings(expires)",
)
CHAPTERS=(
    """CREATE TABLE recording_chapters(id TEXT PRIMARY KEY,
       recording TEXT REFERENCES local_recordings(id) ON DELETE CASCADE,
       start_ms INTEGER NOT NULL,end_ms INTEGER NOT NULL,title TEXT NOT NULL,
       UNIQUE(recording,start_ms),CHECK(start_ms>=0 AND end_ms>start_ms))""",
)
MAX_SIZE=512*1024**2


def directory(store):
    folder=store.root/".highhx-recordings"
    folder.mkdir(mode=0o700,exist_ok=True)
    if folder.is_symlink() or not folder.is_dir() or (os.name=="posix" and folder.stat().st_mode & 0o077):
        raise ValueError("Private recording directory required.")
    return folder


def file_path(store,row):
    if not re.fullmatch("[0-9a-f]{32}",row["id"]):
        raise ValueError("Invalid recording identifier.")
    extension=Path(row["name"]).suffix.lower()
    if extension not in (".webm",".mp4",".m4a"):
        raise ValueError("Select a WebM, MP4 or M4A recording.")
    return directory(store)/(row["id"]+extension)


def check_room(db,room):
    if not isinstance(room,str) or not db.execute("SELECT 1 FROM rooms WHERE id=?",(room,)).fetchone():
        raise ValueError("Open an existing meeting room.")


def expires(days):
    if type(days) is not int or not 0<=days<=3650:
        raise ValueError("Use 0 to 3650 days.")
    return time()+days*86400 if days else None


def save(store,room,name,days,source,length):
    if (not 16<=length<=MAX_SIZE or not isinstance(name,str) or not 1<=len(name)<=200 or
            not name.isprintable() or "/" in name or "\\" in name):
        raise ValueError("Select a named recording up to 512 MiB.")
    expiry=expires(days)
    with store.db.transaction() as db:
        check_room(db,room)
    key=uuid4().hex
    path=file_path(store,dict(id=key,name=name))
    digest=hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix=".incoming-") as output:
        left=length
        while left:
            block=source.read(min(left,1024**2))
            if not block:
                raise ValueError("Recording upload interrupted.")
            if left==length:
                if path.suffix==".webm":
                    valid=block.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in block[:256]
                else:
                    valid=block[4:8]==b"ftyp"
                if not valid:
                    raise ValueError("Recording header does not match the file type.")
            output.write(block)
            digest.update(block)
            left-=len(block)
        output.flush()
        os.fsync(output.fileno())
        linked=False
        try:
            with store.db.transaction() as db:
                check_room(db,room)
                db.execute("INSERT INTO local_recordings VALUES(?,?,?,?,?,?,?,0)",
                           (key,room,name,time(),expiry,length,digest.hexdigest()))
                os.link(output.name,path)
                linked=True
        except Exception:
            if linked:
                path.unlink(missing_ok=True)
            raise
    return {"id":key}


def lookup(store,room,key):
    with store.db.transaction() as db:
        check_room(db,room)
        row=db.execute("""SELECT * FROM local_recordings WHERE id=? AND room=? AND deleted=0
             AND (expires IS NULL OR expires>?)""",(key,room,time())).fetchone()
    if not row:
        raise ValueError("Unknown or expired recording.")
    path=file_path(store,row)
    if path.is_symlink() or not path.is_file() or path.stat().st_size!=row["size"]:
        raise ValueError("Missing or damaged recording. Restore the original backup.")
    return path,row["digest"]


def cleanup(store):
    with store.db.transaction() as db:
        rows=db.execute("""SELECT id,name FROM local_recordings WHERE deleted=1 OR expires<=?
            OR NOT EXISTS(SELECT 1 FROM rooms WHERE rooms.id=local_recordings.room) LIMIT 50""",(time(),)).fetchall()
        for row in rows:
            file_path(store,row).unlink(missing_ok=True)
            db.execute("DELETE FROM local_recordings WHERE id=?",(row["id"],))


def manage(store,data):
    room=data.get("room")
    key=data.get("id")
    action=data.get("action")
    if action=="verify":
        path,expected=lookup(store,room,key)
        digest=hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda:stream.read(1024**2),b""):
                digest.update(block)
        if digest.hexdigest()!=expected:
            raise ValueError("Checksum mismatch. Restore the original backup.")
        return {"sha256":expected}
    with store.db.transaction() as db:
        check_room(db,room)
        if action=="list":
            return [dict(row) for row in db.execute("""SELECT id,name,created,size,expires,
                EXISTS(SELECT 1 FROM speaker_activity s WHERE s.recording=local_recordings.id) AS speakers,
                EXISTS(SELECT 1 FROM local_captions c WHERE c.recording=local_recordings.id) AS captions
                FROM local_recordings WHERE room=? AND deleted=0 AND (expires IS NULL OR expires>?)
                ORDER BY created DESC""",(room,time()))]
        if action in ("recipients","grant_recording"):
            from . import recording_shares
            return recording_shares.manage(db,room,key,data)
        if action=="attach_speakers":
            return speaker_activity.attach(db,room,key,data)
        if action=="remove_speakers":
            if data.get("confirmed") is not True or not db.execute("""DELETE FROM speaker_activity WHERE recording=?
                AND recording IN (SELECT id FROM local_recordings WHERE room=?)""",(key,room)).rowcount:
                raise ValueError("Confirm removal of an existing timeline.")
            return {"ok":True}
        if action in ("chapters","add_chapter","delete_chapter"):
            if not isinstance(key,str) or not db.execute("""SELECT 1 FROM local_recordings WHERE id=?
                    AND room=? AND deleted=0 AND (expires IS NULL OR expires>?)""",(key,room,time())).fetchone():
                raise ValueError("Recording unavailable.")
            if action=="add_chapter":
                start,end,title=data.get("start_ms"),data.get("end_ms"),data.get("title")
                if (type(start) is not int or type(end) is not int or not 0<=start<end<=86400000 or
                    not isinstance(title,str) or not 1<=len(title.strip())<=160 or not title.isprintable()):
                    raise ValueError("Choose a title and increasing times within 24 hours.")
                if db.execute("SELECT count(*) FROM recording_chapters WHERE recording=?",(key,)).fetchone()[0]>=500:
                    raise ValueError("Maximum 500 chapters per recording.")
                if db.execute("""SELECT 1 FROM recording_chapters WHERE recording=?
                        AND start_ms<? AND end_ms>?""",(key,end,start)).fetchone():
                    raise ValueError("Chapter overlaps an existing range.")
                db.execute("INSERT INTO recording_chapters VALUES(?,?,?,?,?)",
                           (uuid4().hex,key,start,end,title.strip()))
            if action=="delete_chapter":
                chapter=data.get("chapter")
                if not isinstance(chapter,str) or not db.execute(
                        "DELETE FROM recording_chapters WHERE recording=? AND id=?",(key,chapter)).rowcount:
                    raise ValueError("Chapter unavailable.")
            return [dict(r) for r in db.execute("""SELECT id,start_ms,end_ms,title FROM recording_chapters
                    WHERE recording=? ORDER BY start_ms""",(key,))]
        if action in ("captions","remove_captions"):
            row=db.execute("""SELECT c.vtt,c.language FROM local_captions c JOIN local_recordings r
                ON r.id=c.recording WHERE r.id=? AND r.room=? AND r.deleted=0
                AND (r.expires IS NULL OR r.expires>?)""",(key,room,time())).fetchone()
            if not row:
                raise ValueError("Captions unavailable.")
            if action=="captions":
                result=dict(row)
                if data.get("speakers") is True:
                    import json
                    timeline=db.execute("SELECT labels,spans FROM speaker_activity WHERE recording=?",(key,)).fetchone()
                    if not timeline:
                        raise ValueError("Speaker timeline unavailable.")
                    result["vtt"]=speaker_activity.annotate(row["vtt"],json.loads(timeline[0]),json.loads(timeline[1]))
                return result
            if data.get("confirmed") is not True:
                raise ValueError("Confirm caption deletion.")
            db.execute("DELETE FROM local_captions WHERE recording=?",(key,))
            return {"ok":True}
        if action=="delete" and data.get("confirmed") is True:
            result=db.execute("UPDATE local_recordings SET deleted=1 WHERE id=? AND room=?",(key,room))
        elif action=="retain":
            result=db.execute("""UPDATE local_recordings SET expires=? WHERE id=? AND room=? AND deleted=0
                AND (expires IS NULL OR expires>?)""",(expires(data.get("days")),key,room,time()))
        else:
            raise ValueError("Unsupported recording operation.")
        if result.rowcount!=1:
            raise ValueError("Recording unavailable.")
    if action=="delete":
        cleanup(store)
    return {"ok":True}
