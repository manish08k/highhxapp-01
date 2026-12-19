"""Owner-initiated reading of Markdown and public room messages. No model downloads."""
from collections import Counter
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import BoundedSemaphore
from time import time

from .room_services import policy_for
from .storage import vault_notes, rel, split_meta

SLOTS=BoundedSemaphore(1)
STOP=set("the and you your this that how what where who when why have are has was were for from with will would can not into but its about which their they our".split())


def words(text):
    return Counter(t for t in re.findall(r"[^\W_]+",text.casefold()) if len(t)>1 and t not in STOP)


def rank(passages,query,count):
    vectors=[words(text) for _,text in passages]
    frequency=Counter(t for vector in vectors for t in vector)
    weights={t:math.log((len(vectors)+1)/(n+0.5))+1 for t,n in frequency.items()}
    terms=words(query) if query else Counter(dict(frequency.most_common(40)))
    scored=[]
    for i,vector in enumerate(vectors):
        score=sum(weights[t]*min(3,n)*math.log1p(terms[t]) for t,n in vector.items() if t in terms)
        if score:scored.append((score/math.sqrt(5+sum(vector.values())),i))
    selected=[]
    for score,index in sorted(scored,key=lambda row:-row[0]):
        keys=set(vectors[index])
        if any(len(keys.intersection(vectors[j]))>.75*max(1,len(keys.union(vectors[j]))) for j in selected):
            continue
        selected.append(index)
        if len(selected)==count:break
    return [passages[i] for i in (selected if query else sorted(selected))]


def model(kind):
    key="HIGHHX_EMBED_GGUF" if kind=="semantic" else "HIGHHX_CHAT_GGUF"
    path=Path(os.getenv(key,""))
    if path.is_absolute() and path.suffix.lower()==".gguf" and path.is_file() and importlib.util.find_spec("llama_cpp"):
        return path


def infer(kind,items,question):
    path=model(kind)
    if not path:raise ValueError("Set a trusted local GGUF model and install llama-cpp-python.")
    try:
        result=subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("reading_worker.py")),kind,str(path)],
            input=json.dumps([items,question]).encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=120)
        if result.returncode:raise ValueError
        return json.loads(result.stdout)
    except (ValueError,OSError,subprocess.TimeoutExpired):
        raise ValueError("Local inference failed. Check model type, memory and context size.") from None


def run(notes,collaboration,data):
    kind=data.get("action")
    if kind=="options":return {"chat":bool(model("chat")),"semantic":bool(model("semantic"))}
    if kind not in ("semantic","answer","summary"):raise ValueError("Unknown reading action.")
    query=data.get("query","")
    if not isinstance(query,str) or len(query)>500 or (kind!="summary" and not query.strip()):
        raise ValueError("Enter a question or search term up to 500 characters.")
    if not SLOTS.acquire(False):raise ValueError("A local reading job is already running.")
    try:
        if kind=="semantic":
            folder=data.get("folder","")
            if not isinstance(folder,str) or len(folder)>1024:raise ValueError("Invalid folder.")
            paths=[];items=[]
            for path in vault_notes():
                name=rel(path)
                if folder and not name.startswith(folder+"/"):continue
                if path.stat().st_size>8*1024*1024:raise ValueError("Narrow the search to notes below 8 MiB.")
                body=split_meta(path.read_text(encoding="utf-8"))[0]
                for i in range(0,len(body),900):
                    if len(items)>=1500:raise ValueError("Narrow the search to a smaller folder.")
                    paths.append(name);items.append(path.stem+"\n"+body[i:i+1000])
            if not items:return {"sources":[]}
            ranked=infer(kind,items,query)
            found={}
            for i in ranked:
                found.setdefault(paths[i],items[i][:300])
                if len(found)>=20:break
            return {"sources":list(found.items())}
        room=data.get("room")
        if room:
            if not isinstance(room,str) or len(room)>40:raise ValueError("Invalid room.")
            with collaboration.db.transaction() as db:
                if not db.execute("SELECT 1 FROM rooms WHERE id=?",(room,)).fetchone():raise ValueError("Room unavailable.")
                policy=policy_for(db,room)
                cutoff=time()-86400*policy['days'] if policy['days'] and not policy['hold'] else 0
                items=[("#"+str(row["id"]),row["name"]+" · "+row["body"]) for row in db.execute("""
                    SELECT id,name,body FROM messages m WHERE room=? AND sent>=? AND body!='' AND NOT EXISTS(
                    SELECT 1 FROM message_blocks WHERE room=m.room AND viewer='owner' AND subject=m.author)
                    ORDER BY id DESC LIMIT 100""",(room,cutoff))][::-1]
        else:
            path=data.get("path")
            if not isinstance(path,str):raise ValueError("Choose a note.")
            body=notes.load(path).body
            if len(body)>2000000:raise ValueError("Choose a note under two million characters.")
            items=[]
            for i,line in enumerate(body.splitlines(),1):
                for sentence in re.split(r'(?<=[.!?])\s+',line.strip()):
                    for start in range(0,len(sentence),900):
                        items.append((f"Line {i}",sentence[start:start+900]))
                        if len(items)>30000:raise ValueError("Too many passages. Select a shorter document.")
        sources=rank(items,query if kind=="answer" else "",8)
        if not sources:return {"sources":[]}
        answer=""
        if data.get("generate") is True:
            answer=infer(kind,[name+" "+text[:750] for name,text in sources],query)
        return {"sources":sources,"answer":answer}
    finally:SLOTS.release()
