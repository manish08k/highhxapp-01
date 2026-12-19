"""Export a consistent room transcript without private preferences or session data."""
import json
from time import time
from zipfile import ZipFile,ZIP_DEFLATED

from .room_services import policy_for


def archive(store,room,path):
    if not isinstance(room,str) or len(room)!=32:
        raise ValueError("Select a room.")
    with store.db.transaction() as db, ZipFile(path,"x",compression=ZIP_DEFLATED) as bundle:
        row=db.execute("SELECT title FROM rooms WHERE id=?",(room,)).fetchone()
        if not row:
            raise ValueError("Room unavailable.")
        policy=policy_for(db,room)
        now=time()
        cutoff=now-policy["days"]*86400 if policy["days"] and not policy["hold"] else 0
        count=0
        size=0
        with bundle.open("messages.jsonl","w") as out:
            for item in db.execute("""SELECT id,name,body,sent,revision,parent,pinned FROM messages
                    WHERE room=? AND sent>=? AND body!='' ORDER BY id""",(room,cutoff)):
                message=dict(item)
                key=item["id"]
                attachment=db.execute("SELECT name FROM post_files WHERE message=?",(key,)).fetchone()
                if attachment:
                    message["attachment"]={"name":attachment[0],"path":f"files/{key}.bin"}
                message["reactions"]=dict(db.execute("""SELECT mark,count(*) FROM message_marks
                    WHERE message=? AND mark!='save' GROUP BY mark""",(key,)))
                poll=db.execute("SELECT choices,closed FROM polls WHERE message=?",(key,)).fetchone()
                if poll:
                    counts=dict(db.execute("SELECT choice,count(*) FROM votes WHERE message=? GROUP BY choice",(key,)))
                    choices=json.loads(poll[0])
                    message["poll"]=dict(choices=choices,closed=bool(poll[1]),
                                         counts=[counts.get(i,0) for i in range(len(choices))])
                encoded=(json.dumps(message,ensure_ascii=False)+"\n").encode()
                size+=len(encoded)
                if size>64*1024**2:
                    raise ValueError("Transcript exceeds the 64 MiB export limit.")
                out.write(encoded)
                count+=1
        for key,content in db.execute("""SELECT f.message,f.content FROM post_files f JOIN messages m
                ON m.id=f.message WHERE m.room=? AND m.sent>=? AND m.body!=''""",(room,cutoff)):
            bundle.writestr(f"files/{key}.bin",content)
        bundle.writestr("room.json",json.dumps(dict(room=room,title=row[0],messages=count,exported=now)))
        store.log(db,room,"Workspace owner",f"exported {count} chat messages")
