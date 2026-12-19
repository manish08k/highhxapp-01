"""Bounded resumable file posts. The message and its file commit together."""
import base64
import re
from hashlib import sha256
from time import time

from .room_services import field, messages

CHUNK = 384 * 1024
MAX_FILE = 16 * 1024**2
SPACE = 64 * 1024**2
ACTIONS = ("room_files_search", "upload_start", "upload_part", "upload_finish", "upload_cancel", "download_part")
SCHEMA = (
    """CREATE TABLE chat_uploads(
      id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
      author TEXT NOT NULL, nonce TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
      digest TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0, expires INTEGER NOT NULL,
      UNIQUE(room,author,nonce))""",
    "CREATE INDEX upload_expiry ON chat_uploads(expires)",
    """CREATE TABLE chat_parts(upload INTEGER NOT NULL REFERENCES chat_uploads(id) ON DELETE CASCADE,
      offset INTEGER NOT NULL, body BLOB NOT NULL, PRIMARY KEY(upload,offset)) WITHOUT ROWID""",
    """CREATE TABLE chat_digests(message INTEGER PRIMARY KEY REFERENCES post_files(message) ON DELETE CASCADE,
      digest TEXT NOT NULL)""",
)


def used(db,room):
    return db.execute("""SELECT coalesce(sum(length(content)),0) FROM post_files
                         JOIN messages ON message=id WHERE room=?""",(room,)).fetchone()[0]


def download(db,room,author,data):
    key,offset=data.get("id"),data.get("offset")
    if type(key)!=int or not 0<key<2**63 or type(offset)!=int or not 0<=offset<MAX_FILE or offset%CHUNK:
        raise ValueError("Invalid download range.")
    row=db.execute("""SELECT f.name,length(f.content) size,substr(f.content,?,?) part,d.digest
        FROM messages m JOIN post_files f ON f.message=m.id LEFT JOIN chat_digests d ON d.message=m.id
        WHERE m.room=? AND m.id=? AND m.body!='' AND NOT EXISTS(
        SELECT 1 FROM message_blocks WHERE room=? AND viewer=? AND subject=m.author)""",
        (offset+1,CHUNK,room,key,room,author)).fetchone()
    if not row or not row["part"]:
        raise ValueError("File unavailable.")
    return {"name":row["name"],"size":row["size"],"digest":row["digest"],
            "content":base64.b64encode(row["part"]).decode()}


def perform(db,room,actor,data,policy):
    action,author=data["action"],actor["id"]
    if action=="room_files_search":
        before=data.get("before",2**63-1)
        query=data.get("query","")
        if type(before)!=int or not 0<before<2**63 or not isinstance(query,str) or len(query)>150:
            raise ValueError("Invalid file search.")
        db.create_function("file_match",1,lambda value:int(query.strip().casefold() in value.casefold()))
        rows=db.execute("""SELECT m.id,m.sent,m.name sender,f.name,length(f.content) bytes
             FROM messages m JOIN post_files f ON m.id=f.message
             WHERE m.room=? AND m.id<? AND m.body!='' AND file_match(f.name)
             AND NOT EXISTS(SELECT 1 FROM message_blocks WHERE room=? AND viewer=? AND subject=m.author)
             ORDER BY m.id DESC LIMIT 51""",(room,before,room,author)).fetchall()
        return dict(items=[dict(row) for row in rows[:50]],before=rows[49]["id"] if len(rows)>50 else None)
    if action=="download_part":
        return download(db,room,author,data)
    now=int(time())
    db.execute("DELETE FROM chat_uploads WHERE expires<=?",(now,))
    nonce=field(data.get("nonce"),80)
    scope=(room,author,nonce)
    upload=db.execute("SELECT * FROM chat_uploads WHERE room=? AND author=? AND nonce=?",scope).fetchone()
    if action=="upload_cancel":
        if upload:
            db.execute("DELETE FROM chat_uploads WHERE id=?",(upload["id"],))
        return {"cancelled":bool(upload)}
    if actor["role"]=="viewer" or (policy["announcements"] and actor["role"] not in ("admin","owner")):
        raise ValueError("Posting permission required.")
    if action in ("upload_start","upload_finish"):
        digest=field(data.get("digest"),64)
        if not re.fullmatch("[a-f0-9]{64}",digest):
            raise ValueError("Invalid file digest.")
        sent=db.execute("""SELECT m.id,d.digest,f.name FROM messages m LEFT JOIN chat_digests d ON d.message=m.id
            LEFT JOIN post_files f ON f.message=m.id WHERE m.room=? AND m.author=? AND m.nonce=?""",scope).fetchone()
        if sent:
            if sent["digest"]!=digest or (action=="upload_start" and sent["name"]!=data.get("name")):
                raise ValueError("File identifier unavailable.")
            return {"id":sent["id"]}
    if action=="upload_start":
        name=field(data.get("name"),120)
        size=data.get("size")
        if (type(size)!=int or not 0<size<=MAX_FILE or not name.isprintable() or name.startswith(".")
                or any(c in name for c in "/\\:") or name!=data["name"]):
            raise ValueError("Choose a valid filename and a file up to 16 MiB.")
        if upload:
            if (upload["name"],upload["size"],upload["digest"])!=(name,size,digest):
                raise ValueError("Upload identifier reused.")
            return {"offset":upload["received"],"chunk":CHUNK}
        count,reserved=db.execute("SELECT count(*),coalesce(sum(size),0) FROM chat_uploads WHERE room=?",(room,)).fetchone()
        if count>=32 or reserved+size+used(db,room)>SPACE:
            raise ValueError("Channel upload limit reached. Cancel unused uploads or free channel storage.")
        db.execute("""INSERT INTO chat_uploads(room,author,nonce,name,size,digest,expires)
                      VALUES(?,?,?,?,?,?,?)""",(*scope,name,size,digest,now+3600))
        return {"offset":0,"chunk":CHUNK}
    if not upload:
        raise ValueError("Upload expired. Select the file again.")
    key=upload["id"]
    if action=="upload_part":
        offset=data.get("offset")
        if type(offset)!=int or not 0<=offset<upload["size"] or offset%CHUNK or offset>upload["received"]:
            raise ValueError("Invalid upload offset.")
        payload=base64.b64decode(field(data.get("content"),CHUNK*4//3),validate=True)
        if len(payload)!=min(CHUNK,upload["size"]-offset):
            raise ValueError("Incomplete file part.")
        if offset<upload["received"]:
            prior=db.execute("SELECT body FROM chat_parts WHERE upload=? AND offset=?",(key,offset)).fetchone()
            if not prior or payload!=prior[0]:
                raise ValueError("Conflicting upload part.")
            return {"offset":upload["received"]}
        db.execute("INSERT INTO chat_parts VALUES(?,?,?)",(key,offset,payload))
        db.execute("UPDATE chat_uploads SET received=received+? WHERE id=?",(len(payload),key))
        return {"offset":offset+len(payload)}
    if upload["received"]!=upload["size"] or digest!=upload["digest"] or used(db,room)+upload["size"]>SPACE:
        raise ValueError("Incomplete upload or channel storage full.")
    blob=bytearray()
    for part in db.execute("SELECT body FROM chat_parts WHERE upload=? ORDER BY offset",(key,)):
        blob.extend(part[0])
    if sha256(blob).hexdigest()!=digest:
        raise ValueError("File integrity check failed. Cancel and upload again.")
    result=messages(db,room,actor,dict(action="send",nonce=nonce,body=upload["name"],parent=data.get("parent")))
    db.execute("INSERT INTO post_files VALUES(?,?,?)",(result["id"],upload["name"],blob))
    db.execute("INSERT INTO chat_digests VALUES(?,?)",(result["id"],digest))
    db.execute("DELETE FROM chat_uploads WHERE id=?",(key,))
    return result
