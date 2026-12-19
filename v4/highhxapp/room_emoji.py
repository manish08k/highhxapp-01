"""Small canonical PNG emoji, scoped to one collaboration room."""
import base64
from io import BytesIO
import re
from uuid import uuid4

SCHEMA=(
    """CREATE TABLE room_emoji(room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
       code TEXT NOT NULL,png BLOB NOT NULL,revision TEXT NOT NULL, PRIMARY KEY(room,code))""",
)


def version(db,room):
    return ",".join(row[0] for row in db.execute("SELECT revision FROM room_emoji WHERE room=? ORDER BY code",(room,)))


def perform(db,room,actor,data,policy):
    action=data["action"]
    if action=="emoji_list":
        return {"version":version(db,room),"images":{row[0]:base64.b64encode(row[1]).decode("ascii")
                for row in db.execute("SELECT code,png FROM room_emoji WHERE room=? ORDER BY code",(room,))}}
    if actor["role"]!="owner":
        raise ValueError("Only the workspace owner manages custom emoji.")
    code=data.get("code")
    if not isinstance(code,str) or not re.fullmatch(":[a-z0-9_]{1,24}:",code):
        raise ValueError("Use a short name with lowercase letters, numbers or underscores.")
    if action=="emoji_remove":
        if policy["hold"]:
            raise ValueError("Emoji removal is frozen by the room hold.")
        if not db.execute("DELETE FROM room_emoji WHERE room=? AND code=?",(room,code)).rowcount:
            raise ValueError("Emoji unavailable.")
        db.execute("DELETE FROM message_marks WHERE mark=? AND message IN (SELECT id FROM messages WHERE room=?)",(code,room))
        return code
    if db.execute("SELECT count(*) FROM room_emoji WHERE room=?",(room,)).fetchone()[0]>=24:
        raise ValueError("Each room supports up to 24 custom emoji.")
    if db.execute("SELECT 1 FROM room_emoji WHERE room=? AND code=?",(room,code)).fetchone():
        raise ValueError("Choose a different emoji name.")
    content=data.get("content")
    if not isinstance(content,str) or len(content)>350000:
        raise ValueError("Choose an emoji image up to 256 KiB.")
    try:
        from PIL import Image,ImageOps
    except ImportError:
        raise ValueError("Install the media extra to add emoji.") from None
    try:
        with Image.open(BytesIO(base64.b64decode(content,validate=True)),formats=("PNG","JPEG","WEBP")) as image:
            if max(image.size)>1024 or getattr(image,"n_frames",1)!=1:
                raise ValueError()
            clean=ImageOps.exif_transpose(image).convert("RGBA")
            clean.thumbnail((48,48),Image.Resampling.LANCZOS)
            clean.info.clear()
            png=BytesIO()
            clean.save(png,"PNG")
    except (Image.DecompressionBombError,OSError,ValueError,SyntaxError):
        raise ValueError("Choose a single PNG, JPEG or WebP up to 1024 pixels per side.") from None
    db.execute("INSERT INTO room_emoji VALUES(?,?,?,?)",(room,code,png.getvalue(),uuid4().hex))
    return code
