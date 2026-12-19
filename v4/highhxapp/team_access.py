"""Scoped project projections for authenticated room members."""
from time import time
from uuid import uuid4

from .project_store import ProjectStore, STATUSES, _timestamp
from . import project_rules

SCHEMA = (
    """CREATE TABLE teams(id TEXT PRIMARY KEY,space TEXT NOT NULL REFERENCES spaces(id),
       name TEXT NOT NULL COLLATE NOCASE, UNIQUE(space,name))""",
    """CREATE TABLE team_members(team TEXT REFERENCES teams(id) ON DELETE CASCADE,
       member TEXT REFERENCES members(id) ON DELETE CASCADE,PRIMARY KEY(team,member))""",
    """CREATE TABLE board_grants(team TEXT REFERENCES teams(id) ON DELETE CASCADE,
       room TEXT REFERENCES rooms(id) ON DELETE CASCADE,uid TEXT NOT NULL,
       access TEXT NOT NULL CHECK(access IN ('read','move')),PRIMARY KEY(team,room,uid))""",
    "CREATE INDEX board_room ON board_grants(room,uid)",
    "CREATE INDEX member_teams ON team_members(member,team)",
)
ACTIONS = ("teams","create_team","delete_team","team_member","board_grant","boards","board","move_card")


def identifier(value):
    if not isinstance(value,str) or len(value)!=32:
        raise ValueError("Invalid identifier.")
    return value


def scope(db, room, data):
    team=identifier(data.get("team"))
    if not db.execute("SELECT 1 FROM teams WHERE id=? AND space=?",(team,room["space"])).fetchone():
        raise ValueError("Team unavailable.")
    return team


def manage(db, room, data, store):
    action=data["action"]
    space=room["space"]
    if action=="teams":
        teams=[dict(r) for r in db.execute("SELECT id,name FROM teams WHERE space=? ORDER BY name",(space,))]
        for team in teams:
            team["members"]=[r[0] for r in db.execute("SELECT member FROM team_members WHERE team=?",(team["id"],))]
            snapshot=db.execute("SELECT revision FROM team_packages WHERE team=? AND room=?",(team["id"],room["id"])).fetchone()
            team["snapshot"]=snapshot[0] if snapshot else 0
            team["grants"]=dict(db.execute("SELECT uid,access FROM board_grants WHERE room=? AND team=?",(room["id"],team["id"])))
        with store.transaction() as projects:
            boards=[dict(r) for r in projects.execute("""SELECT u.uid,p.name FROM projects p
                JOIN project_identity u ON p.id=u.project ORDER BY p.name""")]
        return {"teams":teams,"boards":boards}
    if action=="create_team":
        name=data.get("name")
        if not isinstance(name,str) or not name.strip() or not name.isprintable() or len(name)>80:
            raise ValueError("Choose a team name of up to 80 characters.")
        if not db.execute("INSERT OR IGNORE INTO teams VALUES(?,?,?)",(uuid4().hex,space,name.strip())).rowcount:
            raise ValueError("Team already exists.")
        return "created team "+name.strip()
    team=scope(db,room,data)
    if action=="delete_team":
        db.execute("DELETE FROM teams WHERE id=?",(team,))
        return "deleted team "+team
    if action=="team_member":
        member=identifier(data.get("member"))
        if type(data.get("enabled")) is not bool:
            raise ValueError("Choose membership state.")
        if data["enabled"]:
            if not db.execute("""SELECT 1 FROM members m JOIN rooms r ON r.id=m.room
                WHERE m.id=? AND r.space=? AND (m.expires IS NULL OR m.expires>?)""",(member,space,time())).fetchone():
                raise ValueError("Member unavailable.")
            db.execute("INSERT OR IGNORE INTO team_members VALUES(?,?)",(team,member))
        else:
            db.execute("DELETE FROM team_members WHERE team=? AND member=?",(team,member))
        return ("added " if data["enabled"] else "removed ")+member+" · team "+team
    uid=identifier(data.get("uid"))
    access=data.get("access")
    if access not in ("read","move","none"):
        raise ValueError("Unknown board permission.")
    db.execute("DELETE FROM board_grants WHERE team=? AND room=? AND uid=?",(team,room["id"],uid))
    if access!="none":
        with store.transaction() as projects:
            if not projects.execute("SELECT 1 FROM project_identity WHERE uid=?",(uid,)).fetchone():
                raise ValueError("Project unavailable.")
        db.execute("INSERT INTO board_grants VALUES(?,?,?,?)",(team,room["id"],uid,access))
    return f"board {uid} · team {team} · {access}"


def perform(db,room,actor,data,root):
    store=ProjectStore(root)
    action=data["action"]
    if action not in ("boards","board","move_card"):
        if actor["role"]!="owner":
            raise ValueError("Only the workspace owner can grant project access.")
        return manage(db,room,data,store)
    grants=dict(db.execute("""SELECT g.uid,max(g.access='move') FROM board_grants g
        JOIN teams t ON g.team=t.id JOIN team_members m ON m.team=t.id
        WHERE g.room=? AND t.space=? AND m.member=? GROUP BY g.uid""",
        (room["id"],room["space"],actor["id"])))
    if action=="boards" and not grants:
        return []
    with store.transaction() as projects:
        if action=="boards":
            return [dict(row) for row in projects.execute("""SELECT i.uid,p.name FROM project_identity i
                JOIN projects p ON p.id=i.project ORDER BY p.name""") if row["uid"] in grants]
        uid=identifier(data.get("uid"))
        record=projects.execute("SELECT project FROM project_identity WHERE uid=?",(uid,)).fetchone()
        if uid not in grants or not record:
            raise ValueError("Board unavailable.")
        project=record[0]
        can_move=bool(grants[uid]) and actor["role"] in ("editor","admin")
        rules=project_rules.load(projects,project)["rules"]
        gated=[state for state,rule in rules.items() if rule.get("approval")]
        if action=="board":
            rows=projects.execute("""SELECT id,title,status,priority,assignee,due,points,revision FROM tasks
                WHERE project=? ORDER BY id""",(project,))
            return {"move":can_move,"approval":gated,"tasks":[dict(row) for row in rows]}
        key=data.get("id")
        if (not can_move or type(key) is not int or not 0<key<2**53
                or type(data.get("revision")) is not int or data.get("status") not in STATUSES):
            raise ValueError("Board change denied.")
        task=next((row for row in store._tasks(projects,project) if row["id"]==key),None)
        if not task or task["revision"]!=data["revision"]:
            raise ValueError("Card unavailable or changed. Refresh the board.")
        if task["status"]==data["status"]:
            raise ValueError("Choose a different destination.")
        if data["status"] in gated:
            project_rules.apply(projects,project,task,dict(task,status=data["status"]))
            changed=projects.execute("""INSERT OR IGNORE INTO transition_requests
                (task,revision,destination,requester,display,requested) VALUES(?,?,?,?,?,?)""",
                (key,task["revision"],data["status"],actor["id"],actor["name"],_timestamp())).rowcount
            if changed:
                store._event(projects,key,"Requested "+data["status"]+" by "+actor["id"])
            return f"requested approval for card #{key} to {data['status']}"
        task["status"]=data["status"]
        store._store_task(projects,project,task,key)
        store._event(projects,key,"Moved by room member "+actor["id"])
        return f"moved card #{key} to {task['status']}"
