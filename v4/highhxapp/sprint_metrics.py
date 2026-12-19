"""Transactional scope and completion deltas, including reopened and removed issues."""

def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sprint_changes(
        id INTEGER PRIMARY KEY, sprint INTEGER NOT NULL REFERENCES sprints(id) ON DELETE CASCADE,
        at TEXT NOT NULL, scope INTEGER NOT NULL, done INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS sprint_change_order ON sprint_changes(sprint,id)")
    db.execute("""CREATE TABLE IF NOT EXISTS sprint_tracking(
        sprint INTEGER PRIMARY KEY REFERENCES sprints(id) ON DELETE CASCADE, since TEXT NOT NULL)""")
    now="strftime('%Y-%m-%dT%H:%M:%fZ','now')"
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS sprint_tracking_start AFTER INSERT ON sprints
        BEGIN INSERT INTO sprint_tracking VALUES(NEW.id,{now}); END""")
    # A single baseline for older databases. Earlier changes cannot be reconstructed.
    db.execute(f"""INSERT INTO sprint_changes(sprint,at,scope,done)
        SELECT t.sprint,{now},sum(t.points),sum(CASE WHEN t.status='done' THEN t.points ELSE 0 END)
        FROM tasks t LEFT JOIN sprint_tracking k ON k.sprint=t.sprint
        WHERE t.sprint IS NOT NULL AND k.sprint IS NULL GROUP BY t.sprint""")
    db.execute(f"INSERT OR IGNORE INTO sprint_tracking SELECT id,{now} FROM sprints")
    def delta(ref,sign):
        return f"""INSERT INTO sprint_changes(sprint,at,scope,done)
            SELECT id,{now},{sign}{ref}.points,CASE WHEN {ref}.status='done' THEN {sign}{ref}.points ELSE 0 END
            FROM sprints WHERE id={ref}.sprint AND project={ref}.project;"""
    add=delta('NEW','')
    remove=delta('OLD','-')
    for name,operation,guard,body in (
        ('add','INSERT','NEW.sprint IS NOT NULL',add),
        ('remove','DELETE','OLD.sprint IS NOT NULL',remove),
        ('edit','UPDATE OF points,status,sprint',
         "OLD.sprint IS NOT NEW.sprint OR OLD.points!=NEW.points OR (OLD.status='done')!=(NEW.status='done')",remove+add)):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS sprint_metrics_{name} AFTER {operation} ON tasks
                       WHEN {guard} BEGIN {body} END""")


def history(db,project,sprint):
    entry=db.execute("""SELECT t.since,s.start,s.end FROM sprint_tracking t JOIN sprints s ON t.sprint=s.id
                        WHERE s.id=? AND s.project=?""",(sprint,project)).fetchone()
    if not entry:
        raise ValueError("Sprint unavailable.")
    return dict(entry,events=[dict(row) for row in db.execute("""SELECT at,sum(scope) scope,sum(done) done
        FROM sprint_changes WHERE sprint=? GROUP BY at ORDER BY at""",(sprint,))])
