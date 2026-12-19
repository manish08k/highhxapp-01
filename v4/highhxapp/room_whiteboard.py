"""Room board, shared by Meet and Connect, including participants in breakouts."""
import json
import re
from time import time

SCHEMA=(
    "ALTER TABLE rooms ADD COLUMN board_epoch INTEGER NOT NULL DEFAULT 0",
    """CREATE TABLE board_strokes(
       id INTEGER PRIMARY KEY AUTOINCREMENT,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
       author TEXT NOT NULL,nonce TEXT NOT NULL,shape TEXT NOT NULL,created REAL NOT NULL,
       UNIQUE(room,author,nonce))""",
    "CREATE INDEX board_strokes_room ON board_strokes(room,id)",
    "CREATE INDEX board_rate ON board_strokes(room,author,created)",
)
ACTIONS=("board_state","board_add","board_remove","board_clear")


def shape(value):
    if not isinstance(value,dict):
        raise ValueError("Choose a drawing tool.")
    kind=value.get("tool")
    color=value.get("color")
    width=value.get("width")
    points=value.get("points")
    if (kind not in ("pen","line","rectangle","ellipse","text")
            or not isinstance(color,str) or not re.fullmatch("#[0-9a-fA-F]{6}",color)
            or type(width)!=int or not 1<=width<=18 or not isinstance(points,list)
            or not 1<=len(points)<=512 or (kind=="text" and len(points)!=1)
            or (kind not in ("pen","text") and len(points)!=2)):
        raise ValueError("Invalid drawing style or point count.")
    for point in points:
        if (not isinstance(point,list) or len(point)!=2 or any(type(n)!=int for n in point)
                or not 0<=point[0]<=1280 or not 0<=point[1]<=720):
            raise ValueError("Drawing outside the whiteboard.")
    label=value.get("text","") if kind=="text" else ""
    if kind=="text" and (not isinstance(label,str) or not label.strip() or len(label)>180 or not label.isprintable()):
        raise ValueError("Use a single line of text up to 180 characters.")
    return json.dumps(dict(tool=kind,color=color,width=width,points=points,text=label),separators=(",",":"))


def perform(store,db,room,actor,data,policy):
    key,user=room["id"],actor["id"]
    op=data["action"]
    admin=actor["role"] in ("owner","admin")
    edit=admin or (actor["role"]=="editor" and not policy["announcements"] and not policy["webinar"])
    epoch=room["board_epoch"]
    if op=="board_state":
        known=data.get("known",[])
        if (not isinstance(known,list) or len(known)>1000 or
                any(type(n)!=int or not 0<n<2**53 for n in known)):
            raise ValueError("Invalid board cursor.")
        known=set(known)
        rows=db.execute("""SELECT id,author FROM board_strokes WHERE room=? AND shape!='' AND
            author NOT IN (SELECT subject FROM message_blocks WHERE room=? AND viewer=?) ORDER BY id""",
            (key,key,user)).fetchall()
        missing=[row["id"] for row in rows if row["id"] not in known][:64]
        added=[]
        if missing:
            args=",".join("?" for _ in missing)
            added=[dict(id=r["id"],mine=r["author"]==user,shape=json.loads(r["shape"]))
                   for r in db.execute(f"SELECT * FROM board_strokes WHERE room=? AND id IN ({args}) ORDER BY id",
                                       (key,*missing))]
        return dict(epoch=epoch,ids=[r["id"] for r in rows],added=added,edit=edit,admin=admin,hold=bool(policy["hold"]))
    if not edit:
        raise ValueError("Whiteboard editing permission required.")
    if type(data.get("epoch"))!=int or data["epoch"]!=epoch:
        raise ValueError("The board was cleared. Refresh before drawing.")
    if op=="board_add":
        nonce=data.get("nonce")
        if not isinstance(nonce,str) or not re.fullmatch("[A-Za-z0-9-]{12,80}",nonce):
            raise ValueError("Invalid stroke identifier.")
        encoded=shape(data.get("shape"))
        existing=db.execute("SELECT id,shape FROM board_strokes WHERE room=? AND author=? AND nonce=?",
                            (key,user,nonce)).fetchone()
        if existing:
            if existing["shape"]!=encoded:
                raise ValueError("Stroke identifier already used.")
            return {"id":existing["id"]}
        now=time()
        if db.execute("SELECT count(*) FROM board_strokes WHERE room=? AND author=? AND created>?",
                      (key,user,now-60)).fetchone()[0]>=180:
            raise ValueError("Drawing too quickly. Retry in a minute.")
        count,size=db.execute("SELECT count(*),coalesce(sum(length(shape)),0) FROM board_strokes WHERE room=?",
                              (key,)).fetchone()
        if count>=1000 or size+len(encoded)>3000000:
            raise ValueError("Board full. Export and ask a host to clear it.")
        row=db.execute("INSERT INTO board_strokes(room,author,nonce,shape,created) VALUES(?,?,?,?,?)",
                       (key,user,nonce,encoded,now))
        return {"id":row.lastrowid}
    if policy["hold"]:
        raise ValueError("Whiteboard changes are under preservation hold.")
    if op=="board_clear":
        if not admin:
            raise ValueError("Host permission required.")
        db.execute("DELETE FROM board_strokes WHERE room=?",(key,))
        db.execute("UPDATE rooms SET board_epoch=board_epoch+1 WHERE id=?",(key,))
        store.log(db,key,actor["name"],"cleared shared board")
        return {"epoch":epoch+1}
    stroke=data.get("id")
    if type(stroke)!=int or not 0<stroke<2**53 or not db.execute(
            "UPDATE board_strokes SET shape='' WHERE room=? AND id=? AND (author=? OR ?) AND shape!=''",
            (key,stroke,user,admin)).rowcount:
        raise ValueError("This stroke cannot be removed.")
    store.log(db,key,actor["name"],"removed board stroke #"+str(stroke))
    return {"id":stroke}
