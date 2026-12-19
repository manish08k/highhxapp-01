"""Moderated audience questions, single-choice polls and scored quizzes."""
import json
from time import time
from .room_services import field

SCHEMA=(
    """CREATE TABLE audience_items(
       id INTEGER PRIMARY KEY AUTOINCREMENT,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
       actor TEXT NOT NULL,name TEXT NOT NULL,created REAL NOT NULL,kind TEXT NOT NULL,
       body TEXT NOT NULL,choices TEXT NOT NULL,correct INTEGER,answer TEXT NOT NULL DEFAULT '',
       state TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,nonce TEXT NOT NULL,
       UNIQUE(room,actor,nonce))""",
    "CREATE INDEX audience_room ON audience_items(room,state,id)",
    """CREATE TABLE audience_votes(item INTEGER NOT NULL REFERENCES audience_items(id) ON DELETE CASCADE,
       actor TEXT NOT NULL,choice INTEGER NOT NULL,PRIMARY KEY(item,actor))""",
)
ACTIONS=("audience","audience_post","audience_vote","audience_moderate")


def perform(db,room,actor,data,policy):
    user=actor["id"]
    admin=actor["role"] in ("admin","owner")
    action=data["action"]
    now=time()
    if policy["days"] and not policy["hold"]:
        db.execute("DELETE FROM audience_items WHERE room=? AND created<?",(room,now-policy["days"]*86400))
    if action=="audience":
        before=data.get("before",2**63-1)
        if type(before)!=int or not 0<before<2**63:
            raise ValueError("Invalid page.")
        result=[]
        rows=db.execute("""SELECT id,actor,name,created,kind,body,choices,answer,state,revision,correct
            FROM audience_items WHERE room=? AND id<? AND
            (? OR actor=? OR (state IN ('live','closed') AND actor NOT IN
            (SELECT subject FROM message_blocks WHERE room=? AND viewer=?))) ORDER BY id DESC LIMIT 40""",
            (room,before,admin,user,room,user))
        for row in rows:
            item=dict(row)
            item["mine"]=item.pop("actor")==user
            if not admin and item["state"]!="closed":
                item.pop("correct")
            item["choices"]=json.loads(item["choices"])
            item["counts"]=[0]*max(1,len(item["choices"]))
            item["selected"]=None
            for choice,count,mine in db.execute("""SELECT choice,count(*),max(actor=?) FROM audience_votes
                    WHERE item=? GROUP BY choice""",(user,item["id"])):
                if mine:
                    item["selected"]=choice
                if admin or item["kind"]!="quiz" or item["state"]=="closed":
                    item["counts"][choice]=count
            result.append(item)
        return {"items":result,"admin":admin}
    if action=="audience_post":
        kind=data.get("kind")
        if kind not in ("question","poll","quiz") or (kind!="question" and not admin):
            raise ValueError("Only hosts can create polls and quizzes.")
        body=field(data.get("body"),800)
        nonce=field(data.get("nonce"),80)
        choices=[]
        correct=None
        if kind!="question":
            items=data.get("choices")
            if not isinstance(items,list) or not 2<=len(items)<=8:
                raise ValueError("Provide two to eight choices.")
            choices=[field(v,150) for v in items]
            if len(set(s.casefold() for s in choices))!=len(choices):
                raise ValueError("Choices must be distinct.")
            if kind=="quiz":
                correct=data.get("correct")
                if type(correct)!=int or not 0<=correct<len(choices):
                    raise ValueError("Select a valid correct choice.")
        old=db.execute("SELECT * FROM audience_items WHERE room=? AND actor=? AND nonce=?",(room,user,nonce)).fetchone()
        if old:
            if (old["kind"],old["body"],old["choices"],old["correct"])!=(kind,body,json.dumps(choices),correct):
                raise ValueError("Audience request identifier reused.")
            return {"id":old["id"]}
        if db.execute("SELECT count(*) FROM audience_items WHERE room=? AND actor=? AND created>?",(room,user,now-60)).fetchone()[0]>=6:
            raise ValueError("Audience post limit reached. Wait one minute.")
        key=db.execute("""INSERT INTO audience_items(room,actor,name,created,kind,body,choices,correct,state,nonce)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",(room,user,actor["name"],now,kind,body,json.dumps(choices),correct,
                                            "live" if admin else "pending",nonce)).lastrowid
        return {"id":key}
    key=data.get("id")
    if type(key)!=int or not 0<key<2**63:
        raise ValueError("Invalid audience item.")
    item=db.execute("SELECT * FROM audience_items WHERE room=? AND id=?",(room,key)).fetchone()
    if not item:
        raise ValueError("Item unavailable.")
    if action=="audience_vote":
        choice=data.get("choice")
        if item["state"]!="live" or (not admin and db.execute(
                "SELECT 1 FROM message_blocks WHERE room=? AND viewer=? AND subject=?",(room,user,item["actor"])).fetchone()):
            raise ValueError("Voting unavailable.")
        if choice is None:
            db.execute("DELETE FROM audience_votes WHERE item=? AND actor=?",(key,user))
        elif type(choice)==int and 0<=choice<max(1,len(json.loads(item["choices"]))):
            db.execute("INSERT OR REPLACE INTO audience_votes VALUES(?,?,?)",(key,user,choice))
        else:
            raise ValueError("Invalid vote.")
        return {"ok":True}
    state=data.get("state")
    valid={"pending":("live","dismissed"),"live":("closed","dismissed")}
    if not admin or state not in valid.get(item["state"],()) or data.get("revision")!=item["revision"]:
        raise ValueError("Host access and a current item are required.")
    answer=field(data.get("answer"),2000) if state=="closed" and item["kind"]=="question" else ""
    db.execute("UPDATE audience_items SET state=?,answer=?,revision=revision+1 WHERE id=?",(state,answer,key))
    db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
               (room,actor["name"],f"audience item {key} {state}",now))
    return {"ok":True}
