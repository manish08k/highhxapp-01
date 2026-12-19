"""Attribute captions to consented direct-call inputs, without voice biometrics."""
import json
import re
from time import time

SCHEMA=(
    """CREATE TABLE speaker_consent(id TEXT PRIMARY KEY,room TEXT REFERENCES rooms(id)
        ON DELETE CASCADE,created REAL NOT NULL,labels TEXT NOT NULL)""",
    """CREATE TABLE speaker_activity(recording TEXT PRIMARY KEY REFERENCES local_recordings(id)
        ON DELETE CASCADE,labels TEXT NOT NULL,spans TEXT NOT NULL)""",
)


def authorize(db,room,request,peers):
    labels=[peers[key]["name"] for key in request["roster"]]
    db.execute("INSERT INTO speaker_consent VALUES(?,?,?,?)",
               (request["id"],room,time(),json.dumps(labels)))


def attach(db,room,key,data):
    side=data.get("timeline")
    if (not isinstance(side,dict) or type(side.get("version")) is not int or side["version"]!=1
            or not isinstance(side.get("consent"),str) or not re.fullmatch("[a-f0-9]{32}",side["consent"])
            or not isinstance(key,str)):
        raise ValueError("Select a HIGHHX speaker timeline.")
    row=db.execute("""SELECT c.labels,r.digest FROM speaker_consent c JOIN local_recordings r ON r.room=c.room
            WHERE c.room=? AND c.id=? AND c.created>? AND r.id=? AND r.deleted=0
            AND (r.expires IS NULL OR r.expires>?)""",(room,side["consent"],time()-30*86400,key,time())).fetchone()
    if not row or side.get("digest")!=row["digest"]:
        raise ValueError("Recording mismatch or consent record unavailable.")
    labels=json.loads(row["labels"])
    spans=side.get("spans")
    if not isinstance(spans,list) or len(spans)>30000:
        raise ValueError("Invalid timeline length.")
    ends=[0]*len(labels)
    for span in spans:
        if not isinstance(span,list) or len(span)!=3 or any(type(n) is not int for n in span):
            raise ValueError("Invalid activity span.")
        slot,start,end=span
        if not 0<=slot<len(labels) or not ends[slot]<=start<end<=86400000:
            raise ValueError("Invalid microphone or timing.")
        ends[slot]=end
    inserted=db.execute("INSERT INTO speaker_activity VALUES(?,?,?) ON CONFLICT(recording) DO NOTHING",(key,row["labels"],json.dumps(spans)))
    if not inserted.rowcount:
        raise ValueError("Remove the existing timeline before attaching another.")
    return {"tracks":len(labels),"intervals":len(spans)}


def annotate(vtt,labels,spans):
    from bisect import bisect_right
    import html
    tracks=[[] for _ in labels]
    for slot,start,end in spans:
        tracks[slot].append((start,end))
    def ms(stamp):
        h,m,s=stamp.split(":")
        return (int(h)*3600+int(m)*60)*1000+round(float(s)*1000)
    def cue(match):
        start,end=map(ms,match.groups())
        active=[]
        for slot,track in enumerate(tracks):
            i=bisect_right(track,(start,86400001))
            if (i and track[i-1][1]>start) or (i<len(track) and track[i][0]<end):
                active.append(f"{slot+1} {html.escape(labels[slot])}")
        return match[0]+"[" + (" / ".join(active) or "Unattributed") + "] "
    stamp=r"(\d{2,}:\d\d:\d\d\.\d{3})"
    return re.sub("^"+stamp+" --> "+stamp+r"\n",cue,vtt,flags=re.M)
