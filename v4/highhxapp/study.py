"""Review scheduling stored independently of portable Markdown."""
from hashlib import sha256
import re
from time import time

from .local_database import LocalDatabase
from .storage import vault_notes,split_meta

SCHEMA=((
    """CREATE TABLE reviews(card TEXT PRIMARY KEY, due REAL NOT NULL, days INTEGER NOT NULL,
        revision INTEGER NOT NULL, lapses INTEGER NOT NULL)""",
    "CREATE INDEX due_cards ON reviews(due)",
),(
    """CREATE TABLE study_events(id INTEGER PRIMARY KEY,card TEXT NOT NULL,reviewed REAL NOT NULL,
       grade TEXT NOT NULL,days INTEGER NOT NULL)""",
    "CREATE INDEX study_date ON study_events(reviewed)",
))


def cards(root):
    for path in vault_notes():
        if path.stat().st_size>2_000_000:
            continue
        source,_=split_meta(path.read_text(encoding="utf8",errors="replace"))
        fence=None
        for line in source.splitlines():
            marker=re.match(r"^ {0,3}(`{3,}|~{3,})",line)
            if marker:
                if not fence:
                    fence=marker[1]
                elif marker[1].startswith(fence):
                    fence=None
                continue
            if fence:
                continue
            match=re.fullmatch(r"\s*Q: (.{1,500}?) :: (.{1,2000})",line)
            if match and all(part.strip() for part in match.groups()):
                question,answer=match.groups()
                key=sha256((question+"\0"+answer).encode()).hexdigest()
                yield key,question,answer,path.relative_to(root).as_posix()


def study(root,data):
    db=LocalDatabase(root/".highhx-study.sqlite3",SCHEMA)
    now=time()
    if data.get("action")=="dashboard":
        live={key for key,*_ in cards(root)}
        with db.transaction() as con:
            schedules={r["card"]:r["due"] for r in con.execute("SELECT card,due FROM reviews") if r["card"] in live}
            grades=dict(con.execute("SELECT grade,count(*) FROM study_events WHERE reviewed>=? GROUP BY grade",(now-30*86400,)))
        return dict(total=len(live),new=len(live)-len(schedules),due=sum(d<=now for d in schedules.values()),
                    upcoming=sum(now<d<=now+7*86400 for d in schedules.values()),grades=grades)
    if data.get("action")=="due":
        with db.transaction() as con:
            schedules={r["card"]:r for r in con.execute("SELECT * FROM reviews")}
        results={}
        for key,question,answer,path in cards(root):
            row=schedules.get(key)
            if row and row["due"]>now:
                continue
            results[key]=dict(id=key,question=question,answer=answer,path=path,
                              revision=row["revision"] if row else 0,due=row["due"] if row else now)
        return sorted(results.values(),key=lambda card:card["due"])[:100]
    key,grade=data.get("id"),data.get("grade")
    if (data.get("action")!="rate" or not isinstance(key,str) or not re.fullmatch("[a-f0-9]{64}",key)
            or grade not in ("again","hard","good","easy")):
        raise ValueError("Invalid review.")
    with db.transaction() as con:
        row=con.execute("SELECT * FROM reviews WHERE card=?",(key,)).fetchone()
        revision=row["revision"] if row else 0
        if revision!=data.get("revision") or row and row["due"]>now:
            raise ValueError("Card already reviewed. Reload the deck.")
        previous=row["days"] if row else 0
        days=min(3650,{"again":0,"hard":max(1,round(previous*1.2)),
                       "good":max(2,round(previous*2.5)),"easy":max(4,previous*4)}[grade])
        due=now+(days*86400 or 600)
        lapses=(row["lapses"] if row else 0)+int(grade=="again")
        con.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?)",(key,due,days,revision+1,lapses))
        con.execute("INSERT INTO study_events(card,reviewed,grade,days) VALUES(?,?,?,?)",(key,now,grade,days))
        return {"due":due}
