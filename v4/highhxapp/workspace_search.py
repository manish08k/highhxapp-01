"""Owner-scoped lookup without indexing private vault or room data."""
from time import time

from .project_store import ProjectStore


def lookup(root, collaboration, data):
    query = data.get("query")
    if not isinstance(query,str) or not 1<=len(query.strip())<=200:
        raise ValueError("Search for 1–200 characters.")
    query = query.strip()
    results=[]
    def register(db):
        needle=query.casefold()
        db.create_function("matches_text",1,lambda value:int(needle in (value or "").casefold()))
    projects=ProjectStore(root)
    if projects.database.exists():
        with projects.transaction() as db:
            register(db)
            for row in db.execute("""SELECT id,name FROM projects WHERE
                    matches_text(name||' '||description) ORDER BY id DESC LIMIT 10"""):
                results.append(dict(project=row["id"],title=row["name"],folder="Agile"))
            for row in db.execute("""SELECT t.id,t.project,t.title,p.name FROM tasks t
                    JOIN projects p ON p.id=t.project WHERE matches_text(t.title||' '||t.description||
                    ' '||t.assignee||' '||t.labels) ORDER BY t.id DESC LIMIT 20"""):
                results.append(dict(project=row["project"],task=row["id"],title=row["title"],folder=row["name"]))
    if collaboration.db.path.exists():
        with collaboration.db.transaction() as db:
            register(db)
            for row in db.execute("""SELECT id,title FROM rooms WHERE
                    matches_text(title||' '||markdown) ORDER BY title LIMIT 10"""):
                results.append(dict(room=row["id"],title=row["title"],folder="Rooms"))
            for row in db.execute("""SELECT m.id,m.room,r.title,substr(m.body,1,120) AS excerpt
                    FROM messages m JOIN rooms r ON r.id=m.room LEFT JOIN room_policy p ON p.room=m.room
                    WHERE (p.days IS NULL OR p.days=0 OR p.hold=1 OR m.sent>=?-86400*p.days)
                    AND m.body!='' AND NOT EXISTS(SELECT 1 FROM message_blocks b
                        WHERE b.room=m.room AND b.viewer='owner' AND b.subject=m.author)
                    AND matches_text(m.body) ORDER BY m.id DESC LIMIT 20""",(time(),)):
                results.append(dict(room=row["room"],message=row["id"],title=row["excerpt"],folder=row["title"]))
            for row in db.execute("""SELECT s.room,s.id,s.starts,s.title,r.title room_name FROM meeting_schedule s
                    JOIN rooms r ON r.id=s.room WHERE matches_text(s.title) ORDER BY s.starts DESC LIMIT 20"""):
                results.append(dict(room=row["room"],meeting=row["id"],starts=row["starts"],
                                    title=row["title"],folder="Meet · "+row["room_name"]))
            for row in db.execute("""SELECT m.room,m.id,f.name,r.title FROM post_files f
                    JOIN messages m ON m.id=f.message JOIN rooms r ON r.id=m.room LEFT JOIN room_policy p ON p.room=m.room
                    WHERE m.body!='' AND matches_text(f.name) AND (p.days IS NULL OR p.days=0 OR p.hold=1 OR m.sent>=?-86400*p.days)
                    AND NOT EXISTS(SELECT 1 FROM message_blocks b WHERE b.room=m.room AND b.viewer='owner' AND b.subject=m.author)
                    ORDER BY m.id DESC LIMIT 20""",(time(),)):
                results.append(dict(room=row["room"],message=row["id"],title=row["name"],folder="Files · "+row["title"]))
    return results
