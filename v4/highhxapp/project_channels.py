"""Private project channels. Only aggregate counts may cross the desktop boundary."""
from .project_store import ProjectStore

SCHEMA = ("""CREATE TABLE project_channels(
    uid TEXT PRIMARY KEY, room TEXT UNIQUE NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    sharing INTEGER NOT NULL DEFAULT 0 CHECK(sharing IN (0,1)))""",)


def open_channel(store, db, data):
    projects = ProjectStore(store.root)
    with projects.transaction() as conn:
        project = projects._require(conn, "projects", data.get("project"))
        uid = conn.execute("SELECT uid FROM project_identity WHERE project=?", (project["id"],)).fetchone()[0]
    binding = db.execute("SELECT room FROM project_channels WHERE uid=?", (uid,)).fetchone()
    if binding:
        return {"id": binding["room"]}
    result = store.create(db, {"title": project["name"][:150], "visibility": "private", "category": "Projects"})
    db.execute("INSERT INTO project_channels(uid,room) VALUES (?,?)", (uid,result["id"]))
    return result


def configure(store, db, room, enabled):
    if type(enabled) is not bool:
        raise ValueError("Choose whether to share project totals.")
    if not db.execute("UPDATE project_channels SET sharing=? WHERE room=?", (enabled,room)).rowcount:
        raise ValueError("No linked project.")
    store.log(db,room,"Workspace owner","enabled project totals" if enabled else "disabled project totals")
    return {"sharing": enabled}


def progress(store, db, room, owner):
    link = db.execute("SELECT uid,sharing FROM project_channels WHERE room=?", (room,)).fetchone()
    if not link:
        return None
    result = {"sharing": bool(link["sharing"]), "manage": owner}
    if link["sharing"]:
        projects = ProjectStore(store.root)
        if not projects.database.exists():
            return result
        with projects.transaction() as conn:
            stats = conn.execute("""SELECT count(t.id) total,
                count(CASE WHEN t.status='done' THEN 1 END) completed,
                coalesce(sum(CASE WHEN t.status!='done' THEN t.points END),0) remaining
                FROM project_identity i LEFT JOIN tasks t ON t.project=i.project
                WHERE i.uid=? GROUP BY i.project""", (link["uid"],)).fetchone()
            if stats:
                result.update(dict(stats))
    return result
