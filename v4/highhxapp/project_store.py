"""Transactional local projects, tasks, sprints and project activity."""

from calendar import monthrange
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import uuid
from typing import Iterator

from . import project_rules, issue_sources, project_portfolio, project_sla, project_deployments, project_lanes
from .project_schedule import schedule_tasks, validate_task_graph


STATUSES = ("backlog", "todo", "doing", "done")
PRIORITIES = ("none", "low", "normal", "high", "urgent")
TASK_COLUMNS = (
    "title", "description", "status", "priority", "assignee", "labels", "start", "due",
    "recurrence", "points", "parent", "milestone", "sprint", "notify_due",
)
SCHEMA = (
    """CREATE TABLE projects (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
        created TEXT NOT NULL)""",
    """CREATE TABLE milestones (
        id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, due TEXT NOT NULL)""",
    """CREATE TABLE sprints (
        id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, goal TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL)""",
    """CREATE TABLE tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        title TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL
            CHECK (status IN ('backlog', 'todo', 'doing', 'done')),
        priority TEXT NOT NULL CHECK (priority IN ('none', 'low', 'normal', 'high', 'urgent')),
        assignee TEXT NOT NULL, labels TEXT NOT NULL, start TEXT NOT NULL, due TEXT NOT NULL,
        recurrence TEXT NOT NULL CHECK (recurrence IN ('', 'daily', 'weekly', 'monthly')),
        points INTEGER NOT NULL CHECK (points BETWEEN 0 AND 1000),
        parent INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        milestone INTEGER REFERENCES milestones(id) ON DELETE SET NULL,
        sprint INTEGER REFERENCES sprints(id) ON DELETE SET NULL,
        created TEXT NOT NULL, completed TEXT, revision INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE dependencies (
        task INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        prerequisite INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        PRIMARY KEY (task, prerequisite), CHECK(task != prerequisite))""",
    """CREATE TABLE comments (
        id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        body TEXT NOT NULL, created TEXT NOT NULL)""",
    """CREATE TABLE attachments (
        task INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        name TEXT NOT NULL, PRIMARY KEY (task, name))""",
    """CREATE TABLE activity (
        id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        happened TEXT NOT NULL, summary TEXT NOT NULL)""",
    """CREATE TABLE templates (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL)""",
    "CREATE INDEX project_tasks ON tasks(project, status, due)",
    "CREATE INDEX project_activity ON activity(project, id DESC)",
    "CREATE INDEX task_comments ON comments(task, id)",
)


def _text(value, limit: int, label: str, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(label + " must be text.")
    value = value.strip()
    if len(value) > limit or required and not value:
        raise ValueError(f"{label} must contain {'1' if required else '0'}–{limit} characters.")
    return value


def _date(value) -> str:
    text = _text(value, 10, "Date")
    try:
        return date.fromisoformat(text).isoformat() if text else ""
    except ValueError as error:
        raise ValueError("Use a valid calendar date.") from error


def _id(value, *, optional=False) -> int | None:
    if value in (None, "") and optional:
        return None
    if type(value) is not int or not 0 < value < 2**53:
        raise ValueError("Invalid project or task identifier.")
    return value


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _advance(value: str, cadence: str) -> str:
    current = date.fromisoformat(value) if value else date.today()
    if cadence == "monthly":
        return (current.replace(day=28) + timedelta(days=4)).replace(day=1).isoformat()
    return (current + timedelta(days=7 if cadence == "weekly" else 1)).isoformat()


class ProjectStore:
    def __init__(self, root: Path) -> None:
        self.database = root / ".highhx-projects.sqlite3"
        self.assets = root / "_assets"

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if self.database.is_symlink():
            raise ValueError("Project storage must be a local file.")
        try:
            fd = os.open(self.database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with closing(sqlite3.connect(self.database, timeout=8)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA:
                    connection.execute(statement)
                connection.execute("PRAGMA user_version = 1")
            if version <= 1:
                connection.execute("ALTER TABLE tasks ADD COLUMN repeated INTEGER NOT NULL DEFAULT 0")
                connection.execute("ALTER TABLE tasks ADD COLUMN recurrence_day INTEGER")
                connection.execute("PRAGMA user_version = 2")
            if version <= 2:
                connection.execute("ALTER TABLE tasks ADD COLUMN notify_due INTEGER NOT NULL DEFAULT 0")
                connection.execute("PRAGMA user_version = 3")
            elif version != 3:
                raise ValueError("Open this project database with its compatible HIGHHXAPP version.")
            connection.execute("""CREATE TABLE IF NOT EXISTS task_details(
                task INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE, uid TEXT UNIQUE,
                bucket TEXT DEFAULT 'Anytime', area TEXT DEFAULT '', checks TEXT DEFAULT '[]')""")
            connection.execute("""CREATE TABLE IF NOT EXISTS task_flow(
                id INTEGER PRIMARY KEY,task INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                status TEXT NOT NULL,at TEXT NOT NULL)""")
            connection.execute("CREATE INDEX IF NOT EXISTS flow_task ON task_flow(task,id)")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS flow_insert AFTER INSERT ON tasks BEGIN
                INSERT INTO task_flow(task,status,at) VALUES(NEW.id,NEW.status,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS flow_change AFTER UPDATE OF status ON tasks
                WHEN OLD.status!=NEW.status BEGIN
                INSERT INTO task_flow(task,status,at) VALUES(NEW.id,NEW.status,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END""")
            connection.execute("""INSERT INTO task_flow(task,status,at)
                SELECT id,status,strftime('%Y-%m-%dT%H:%M:%fZ','now') FROM tasks t
                WHERE NOT EXISTS(SELECT 1 FROM task_flow f WHERE f.task=t.id)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS task_history(
                task INTEGER REFERENCES tasks(id) ON DELETE CASCADE, happened TEXT, summary TEXT)""")
            connection.executemany("INSERT INTO task_details(task,uid) VALUES (?,?)",
                [(row[0],str(uuid.uuid4())) for row in connection.execute(
                    "SELECT id FROM tasks WHERE id NOT IN (SELECT task FROM task_details)")])
            connection.execute("""CREATE TABLE IF NOT EXISTS issue_fields(
                task INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,data TEXT NOT NULL)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS worklogs(
                id INTEGER PRIMARY KEY, task INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
                minutes INTEGER NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL)""")
            connection.execute("CREATE INDEX IF NOT EXISTS worklog_task ON worklogs(task,id)")
            connection.execute("""CREATE TABLE IF NOT EXISTS project_identity(
                project INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,uid TEXT UNIQUE NOT NULL)""")
            connection.execute("""INSERT INTO project_identity(project,uid) SELECT id,lower(hex(randomblob(16)))
                FROM projects WHERE id NOT IN (SELECT project FROM project_identity)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS project_rules(
                project INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL,rules TEXT NOT NULL)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS transition_requests(
                id INTEGER PRIMARY KEY AUTOINCREMENT, task INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL, destination TEXT NOT NULL, requester TEXT NOT NULL,
                display TEXT NOT NULL, requested TEXT NOT NULL, UNIQUE(task,destination))""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS expire_transitions AFTER UPDATE OF revision ON tasks
                WHEN NEW.revision!=OLD.revision BEGIN DELETE FROM transition_requests WHERE task=NEW.id; END""")
            connection.execute("""CREATE TABLE IF NOT EXISTS sprint_reviews(
                sprint INTEGER PRIMARY KEY REFERENCES sprints(id) ON DELETE CASCADE,
                capacity INTEGER NOT NULL,retro TEXT NOT NULL)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS issue_templates(
                project INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                name TEXT NOT NULL COLLATE NOCASE,content TEXT NOT NULL,revision INTEGER NOT NULL,
                PRIMARY KEY(project,name))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS issue_relationships(
                source INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                target INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,PRIMARY KEY(source,target,kind),CHECK(source!=target))""")
            connection.execute("CREATE INDEX IF NOT EXISTS issue_incoming ON issue_relationships(target)")
            connection.execute("""CREATE TABLE IF NOT EXISTS issue_watches(
                task INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
                serial INTEGER NOT NULL DEFAULT 0,seen INTEGER NOT NULL DEFAULT 0)""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS watch_task_activity AFTER INSERT ON task_history
                BEGIN UPDATE issue_watches SET serial=serial+1 WHERE task=NEW.task; END""")
            connection.execute("CREATE INDEX IF NOT EXISTS issue_history_task ON task_history(task)")
            connection.execute("""CREATE TABLE IF NOT EXISTS comment_revisions(
                comment INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL,body TEXT NOT NULL,changed TEXT NOT NULL,
                PRIMARY KEY(comment,revision))""")
            from . import sprint_metrics
            sprint_metrics.install(connection)
            project_portfolio.install(connection)
            project_sla.install(connection)
            project_deployments.install(connection)
            project_lanes.install(connection)
            connection.execute("""CREATE TABLE IF NOT EXISTS workflow_library(
                name TEXT COLLATE NOCASE PRIMARY KEY, version TEXT NOT NULL, rules TEXT NOT NULL)""")
            try:
                yield connection
            except sqlite3.IntegrityError as exc:
                if str(exc)=="Portfolio policy conflict":
                    raise ValueError("In-progress work conflicts with a group policy. Check assignees, deadlines and work limits.") from None
                raise

    @staticmethod
    def _require(connection, entity, identifier, project=None):
        statement = f"SELECT * FROM {entity} WHERE id = ?"
        params = [_id(identifier)]
        if project is not None:
            statement += " AND project = ?"
            params.append(project)
        row = connection.execute(statement, params).fetchone()
        if row is None:
            raise ValueError("This project item no longer exists.")
        return row

    @staticmethod
    def _log(connection, project, message):
        connection.execute("INSERT INTO activity(project, happened, summary) VALUES (?, ?, ?)",
                           (project, _timestamp(), message))

    @staticmethod
    def _project_values(data):
        return (_text(data.get("name", ""), 100, "Project name", True),
                _text(data.get("description", ""), 12000, "Project description"))

    def _create(self, connection, data):
        name, description = self._project_values(data)
        project = connection.execute("INSERT INTO projects(name, description, created) VALUES (?, ?, ?)",
                                     (name, description, _timestamp())).lastrowid
        self._log(connection, project, "Created project " + name)
        return project

    def _task_values(self, connection, project, data):
        if not isinstance(data, dict):
            raise ValueError("A task must be an object.")
        status, priority = data.get("status", "todo"), data.get("priority", "normal")
        recurrence = data.get("recurrence", "")
        if status not in STATUSES or priority not in PRIORITIES or recurrence not in ("", "daily", "weekly", "monthly"):
            raise ValueError("Choose a supported status, priority, and recurrence.")
        start, due = _date(data.get("start", "")), _date(data.get("due", ""))
        if start and due and due < start:
            raise ValueError("Due date must be on or after start date.")
        if recurrence and not due:
            raise ValueError("Recurring tasks require a due date.")
        labels = data.get("labels", [])
        if not isinstance(labels, list) or len(labels) > 30:
            raise ValueError("Choose up to 30 labels.")
        labels = list(dict.fromkeys(_text(label, 45, "Label", True) for label in labels))
        points = data.get("points", 0)
        if type(points) is not int or not 0 <= points <= 1000:
            raise ValueError("Points must be a whole number from 0 to 1,000.")
        notify_due = data.get("notify_due", False)
        if notify_due not in (0, 1) or type(notify_due) not in (bool, int):
            raise ValueError("Choose whether reminders are enabled.")
        if notify_due and not due:
            raise ValueError("Add a due date before enabling a task reminder.")
        refs = []
        for key, entity in (("parent", "tasks"), ("milestone", "milestones"), ("sprint", "sprints")):
            value = _id(data.get(key), optional=True)
            if value is not None:
                self._require(connection, entity, value, project)
            refs.append(value)
        return (
            _text(data.get("title", ""), 180, "Task title", True),
            _text(data.get("description", ""), 60000, "Task description"),
            status, priority, _text(data.get("assignee", ""), 100, "Assignee"),
            json.dumps(labels, ensure_ascii=False), start, due, recurrence, points, *refs, int(notify_due),
        )

    @staticmethod
    def _issue(db, task, data):
        if not any(k in data for k in ("issue_type","custom_fields","collaborators","estimate_minutes","development_links")):
            return
        previous=db.execute("SELECT data FROM issue_fields WHERE task=?",(task,)).fetchone()
        merged={**(json.loads(previous[0]) if previous else {}),**data}
        payload=ProjectStore._issue_properties(merged)
        db.execute("INSERT OR REPLACE INTO issue_fields VALUES (?,?)",(task,json.dumps(payload)))

    @staticmethod
    def _issue_properties(merged):
        kind=_text(merged.get("issue_type","Task"),60,"Issue type",True)
        fields=merged.get("custom_fields",{})
        people=merged.get("collaborators",[])
        estimate=merged.get("estimate_minutes",0)
        if (not isinstance(fields,dict) or len(fields)>50 or not isinstance(people,list) or len(people)>50
                or type(estimate) is not int or not 0<=estimate<=1000000):
            raise ValueError("Check issue properties and estimated minutes.")
        normalized={_text(k,64,"Property",True):_text(v,500,"Property value") for k,v in fields.items()}
        people=list(dict.fromkeys(_text(v,100,"Collaborator",True) for v in people))
        payload=dict(issue_type=kind,custom_fields=normalized,collaborators=people,estimate_minutes=estimate)
        if "development_links" in merged:
            payload["development_links"]=issue_sources.normalize(merged["development_links"])
        if len(normalized)!=len(fields):
            raise ValueError("Duplicate custom field name.")
        return payload

    def _save_issue_template(self,db,project,name,source,version=0):
        name=_text(name,100,"Template name",True)
        if not isinstance(source,dict):
            raise ValueError("Choose a source issue.")
        keys=("title","description","priority","points","labels","issue_type","custom_fields",
              "estimate_minutes","assignee","collaborators")
        draft={k:source[k] for k in keys if k in source}
        self._task_values(db,project,draft)
        draft.update(self._issue_properties(draft))
        existing=db.execute("SELECT revision FROM issue_templates WHERE project=? AND name=? COLLATE NOCASE",
                            (project,name)).fetchone()
        if type(version)!=int or version!=(existing[0] if existing else 0):
            raise ValueError("Template changed. Reload and choose another name or replace the current template.")
        if not existing and db.execute("SELECT count(*) FROM issue_templates WHERE project=?",(project,)).fetchone()[0]>=100:
            raise ValueError("Up to 100 issue templates per project.")
        db.execute("""INSERT INTO issue_templates(project,name,content,revision) VALUES(?,?,?,1)
                   ON CONFLICT(project,name) DO UPDATE SET content=excluded.content,revision=revision+1""",
                   (project,name,json.dumps(draft)))
        self._log(db,project,"Saved issue template "+name)

    def _relationships(self,db,project,source,links,mapping=None):
        if not isinstance(links,list) or len(links)>100:
            raise ValueError("Choose up to 100 issue relationships.")
        records=set()
        for link in links:
            if not isinstance(link,dict) or link.get("kind") not in ("related","duplicates","supersedes","causes"):
                raise ValueError("Invalid relationship type.")
            target=_id(link.get("target"))
            if mapping is not None:
                target=mapping.get(target)
            self._require(db,"tasks",target,project)
            if source==target:
                raise ValueError("Choose another issue to link.")
            records.add((source,target,link["kind"]))
        db.execute("DELETE FROM issue_relationships WHERE source=?",(source,))
        db.executemany("INSERT INTO issue_relationships VALUES(?,?,?)",sorted(records))

    @staticmethod
    def _bulk_changes(task,changes):
        updated=dict(task)
        for key,value in changes.items():
            if key in ("add_label","remove_label","add_collaborator","remove_collaborator"):
                name="labels" if key.endswith("label") else "collaborators"
                entry=_text(value,45 if name=="labels" else 100,name,True)
                items=updated.get(name,[])
                updated[name]=list(dict.fromkeys([*items,entry])) if key.startswith("add") else [x for x in items if x!=entry]
            else:
                updated[key]=value
        return updated

    def _worklog(self,db,task,data,importing=False):
        if not isinstance(data,dict):
            raise ValueError("Invalid time entry.")
        minutes=data.get("minutes")
        if type(minutes) is not int or not 1<=minutes<=1440:
            raise ValueError("Log between 1 and 1440 minutes.")
        note=_text(data.get("note",""),500,"Work log")
        stamp=self._import_timestamp(data.get("created")) if importing else _timestamp()
        db.execute("INSERT INTO worklogs(task,minutes,note,created) VALUES (?,?,?,?)",(task,minutes,note,stamp))
        if not importing:
            self._event(db,task,f"Logged {minutes} minutes")

    def _tasks(self, connection, project):
        tasks = [dict(row) for row in connection.execute("SELECT * FROM tasks WHERE project = ? ORDER BY id", (project,))]
        by_id = {row["id"]: row for row in tasks}
        for row in tasks:
            row["labels"] = json.loads(row["labels"])
            row["dependencies"] = []
            row["relationships"] = []
        for source,target,kind in connection.execute("""SELECT r.source,r.target,r.kind FROM issue_relationships r
                JOIN tasks t ON t.id=r.source WHERE t.project=? ORDER BY r.source,r.target,r.kind""",(project,)):
            by_id[source]["relationships"].append(dict(target=target,kind=kind))
        for task, prerequisite in connection.execute(
            "SELECT d.task, d.prerequisite FROM dependencies d JOIN tasks t ON t.id = d.task "
            "WHERE t.project = ? ORDER BY d.prerequisite", (project,)
        ):
            by_id[task]["dependencies"].append(prerequisite)
        for detail in connection.execute("SELECT d.* FROM task_details d JOIN tasks t ON d.task=t.id WHERE t.project=?", (project,)):
            by_id[detail["task"]].update(uid=detail["uid"],bucket=detail["bucket"],area=detail["area"],checks=json.loads(detail["checks"]))
        for row in connection.execute("SELECT f.task,f.data FROM issue_fields f JOIN tasks t ON t.id=f.task WHERE t.project=?",(project,)):
            by_id[row["task"]].update(json.loads(row["data"]))
        for row in connection.execute('SELECT task,name FROM task_lanes WHERE project=?',(project,)):
            by_id[row['task']]['lane']=row['name']
        return tasks

    @staticmethod
    def _insert_task(connection, project, values, completed=None):
        return connection.execute(
            f"INSERT INTO tasks(project,{','.join(TASK_COLUMNS)},created,completed) "
            f"VALUES ({','.join('?' for _ in range(len(TASK_COLUMNS) + 3))})",
            (project, *values, _timestamp(), completed),
        ).lastrowid

    @staticmethod
    def _details(connection, task, value):
        area = _text(value.get("area", ""), 80, "Area")
        bucket = value.get("bucket", "Anytime")
        checks = value.get("checks", [])
        if bucket not in ("Inbox", "Anytime", "Someday") or not isinstance(checks, list) or len(checks)>100:
            raise ValueError("Invalid task list or checklist.")
        clean = []
        for item in checks:
            if not isinstance(item, dict) or not isinstance(item.get("done"), bool):
                raise ValueError("Invalid checklist entry.")
            clean.append({"title": _text(item["title"], 240, "Checklist entry", True), "done": item["done"]})
        connection.execute("UPDATE task_details SET area=?,bucket=?,checks=? WHERE task=?",
                           (area,bucket,json.dumps(clean),task))

    def _planner(self, connection, project, data):
        tasks = self._tasks(connection, project)
        by_id = {task["id"]:task for task in tasks}
        if data["action"] == "planner":
            return {"tasks":tasks}
        if data["action"] == "receive_tasks":
            if data.get("confirm") is not True:
                raise ValueError("Review incoming task changes.")
            known = {t["uid"]:t["id"] for t in tasks}
            updates = data["updates"]
            if not isinstance(updates,list) or len(updates)>1500:
                raise ValueError("Receive up to 1,500 changes.")
            for row in updates:
                uid = str(uuid.UUID(row["uid"]))
                if uid not in known:
                    if row.get("revision") is not None:
                        raise ValueError("This task was removed. Refresh first.")
                    if connection.execute("SELECT 1 FROM task_details WHERE uid=?", (uid,)).fetchone():
                        raise ValueError("This task belongs to another project.")
                    tid = self._store_task(connection,project,{"title":row["title"]})
                    connection.execute("UPDATE task_details SET uid=? WHERE task=?", (uid,tid))
                    known[uid]=tid
                    row["revision"]=connection.execute("SELECT revision FROM tasks WHERE id=?", (tid,)).fetchone()[0]
                elif not isinstance(row.get("revision"),int):
                    raise ValueError("Task changed during sync.")
            for row in updates:
                tid=known[row["uid"]]
                previous=by_id.get(tid,{})
                values={k:row[k] for k in TASK_COLUMNS if k not in ("parent","milestone","sprint")}
                values.update(revision=row["revision"],milestone=previous.get("milestone"),sprint=previous.get("sprint"),
                              parent=known[row["parent"]] if row.get("parent") else None,
                              dependencies=[known[key] for key in row["dependencies"]])
                self._store_task(connection,project,values,tid,receiving=True)
                self._details(connection,tid,row)
            return {"ok":True}
        task = by_id[_id(data["id"])]
        if data["action"] == "task_history":
            return {"events":[dict(r) for r in connection.execute(
                "SELECT happened,summary FROM task_history WHERE task=? ORDER BY rowid DESC LIMIT 200",(task["id"],))]}
        if data.get("revision") != task["revision"]:
            raise ValueError("This task changed. Refresh the project.")
        self._details(connection,task["id"],data)
        connection.execute("UPDATE tasks SET revision=revision+1 WHERE id=?", (task["id"],))
        self._event(connection,task["id"],"Updated list, area or checklist")
        return {"ok":True}

    @staticmethod
    def _event(connection,task,summary):
        connection.execute("INSERT INTO task_history VALUES(?,?,?)",(task,_timestamp(),summary))

    def _store_task(self, connection, project, data, task_id=None, receiving=False):
        previous = self._require(connection, "tasks", task_id, project) if task_id else None
        data=project_rules.apply(connection,project,previous,data)
        values = self._task_values(connection, project, data)
        if previous is not None and data.get("revision") != previous["revision"]:
            raise ValueError("This task changed. Reload it before saving.")
        finished = values[2] == "done"
        done = previous["completed"] if previous is not None and previous["completed"] else _timestamp()
        if previous is None:
            if connection.execute("SELECT count(*) FROM tasks WHERE project = ?", (project,)).fetchone()[0] >= 1500:
                raise ValueError("A project can hold up to 1,500 tasks.")
            task_id = self._insert_task(connection, project, values, done if finished else None)
            connection.execute("INSERT INTO task_details(task,uid) VALUES (?,?)",(task_id,str(uuid.uuid4())))
            self._details(connection,task_id,data)
        else:
            assignments = ", ".join(column + " = ?" for column in TASK_COLUMNS)
            connection.execute(f"UPDATE tasks SET {assignments}, completed = ?, revision = revision + 1 WHERE id = ?",
                               (*values, done if finished else None, task_id))
        project_lanes.assign(connection,project,task_id,values[2],data)
        self._issue(connection,task_id,data)
        if "relationships" in data:
            self._relationships(connection,project,task_id,data["relationships"])
        dependencies = data.get("dependencies", [])
        if not isinstance(dependencies, list) or len(dependencies) > 100:
            raise ValueError("Choose up to 100 prerequisites.")
        dependencies = list(dict.fromkeys(_id(value) for value in dependencies))
        for prerequisite in dependencies:
            self._require(connection, "tasks", prerequisite, project)
            if prerequisite == task_id:
                raise ValueError("A task cannot depend on itself.")
        connection.execute("DELETE FROM dependencies WHERE task = ?", (task_id,))
        connection.executemany("INSERT INTO dependencies VALUES (?, ?)", [(task_id, dep) for dep in dependencies])
        validate_task_graph(self._tasks(connection, project))
        self._log(connection, project, ("Created task " if previous is None else "Updated task ") + values[0])
        self._event(connection,task_id,("Received " if receiving else "Saved ")+values[0]+" · "+values[2]+" · "+(values[7] or "No due date"))
        if (not receiving and previous is not None and previous["status"] != "done" and not previous["repeated"]
                and finished and values[8]):
            anchor = previous["recurrence_day"] if previous["due"] == values[7] else None
            self._repeat_task(connection, project, values, dependencies, anchor, task_id)
            connection.execute("UPDATE tasks SET repeated = 1 WHERE id = ?", (task_id,))
        return task_id

    def _repeat_task(self, connection, project, values, dependencies, anchor, prior):
        if connection.execute("SELECT count(*) FROM tasks WHERE project = ?", (project,)).fetchone()[0] >= 1500:
            raise ValueError("A project can hold up to 1,500 tasks.")
        values = list(values)
        previous_due = date.fromisoformat(values[7])
        next_due = date.fromisoformat(_advance(values[7], values[8]))
        if values[8] == "monthly":
            anchor = anchor or previous_due.day
            next_due = next_due.replace(day=min(anchor, monthrange(next_due.year, next_due.month)[1]))
        values[7] = next_due.isoformat()
        if values[6]:
            values[6] = (date.fromisoformat(values[6]) + (next_due - previous_due)).isoformat()
        values[12] = None  # Recurrences re-enter the backlog without a sprint assignment.
        values[2] = "backlog"
        task = self._insert_task(connection, project, values)
        details=connection.execute("SELECT * FROM task_details WHERE task=?", (prior,)).fetchone()
        steps=json.loads(details["checks"])
        for step in steps:
            step["done"]=False
        connection.execute("INSERT INTO task_details VALUES (?,?,?,?,?)",
                           (task,str(uuid.uuid4()),details["bucket"],details["area"],json.dumps(steps)))
        connection.execute("INSERT INTO issue_fields SELECT ?,data FROM issue_fields WHERE task=?",(task,prior))
        self._event(connection,task,"Scheduled recurrence for "+values[7])
        connection.execute("UPDATE tasks SET recurrence_day = ? WHERE id = ?", (anchor, task))
        connection.executemany("INSERT INTO dependencies VALUES (?, ?)", [(task, dep) for dep in dependencies])
        self._log(connection, project, f"Scheduled {values[0]} again for {values[7]}")

    def _named_item(self, connection, project, kind, data):
        entity = "milestones" if kind == "milestone" else "sprints"
        identifier = _id(data.get("id"), optional=True)
        name = _text(data.get("name", ""), 100, kind.capitalize(), True)
        if kind == "milestone":
            fields = {"name": name, "due": _date(data.get("due", ""))}
        else:
            start, end = _date(data.get("start", "")), _date(data.get("end", ""))
            if not start or not end or end < start or (date.fromisoformat(end) - date.fromisoformat(start)).days > 365:
                raise ValueError("A sprint needs a valid date range of up to 366 days.")
            fields = {"name": name, "goal": _text(data.get("goal", ""), 6000, "Sprint goal"),
                      "start": start, "end": end}
        if identifier:
            self._require(connection, entity, identifier, project)
            assignments = ", ".join(field + " = ?" for field in fields)
            connection.execute(f"UPDATE {entity} SET {assignments} WHERE id = ?", (*fields.values(), identifier))
        else:
            columns = ",".join(fields)
            parameters = ",".join("?" for _ in fields)
            identifier = connection.execute(f"INSERT INTO {entity}(project,{columns}) VALUES (?,{parameters})",
                                            (project, *fields.values())).lastrowid
        if kind=="sprint" and ("capacity" in data or "retro" in data):
            current=connection.execute("SELECT capacity,retro FROM sprint_reviews WHERE sprint=?",(identifier,)).fetchone()
            capacity=data.get("capacity",current[0] if current else 0)
            if type(capacity) is not int or not 0<=capacity<=1500000:
                raise ValueError("Set a sprint capacity from 0 to 1,500,000 points.")
            retro=_text(data.get("retro",current[1] if current else ""),16000,"Retrospective")
            connection.execute("INSERT OR REPLACE INTO sprint_reviews VALUES(?,?,?)",(identifier,capacity,retro))
        self._log(connection, project, f"Saved {kind} {name}")
        return identifier

    def _document(self, connection, project):
        data = dict(self._require(connection, "projects", project))
        data["lanes"]=[dict(row) for row in connection.execute(
            "SELECT name,state FROM project_lanes WHERE project=? ORDER BY rowid",(project,))]
        data["workflow"]=project_rules.load(connection,project)
        data["issue_templates"]=[dict(name=row["name"],revision=row["revision"],task=json.loads(row["content"]))
            for row in connection.execute("SELECT * FROM issue_templates WHERE project=? ORDER BY name",(project,))]
        data["tasks"] = self._tasks(connection, project)
        for table in ("milestones", "sprints"):
            data[table] = [dict(row) for row in connection.execute(
                f"SELECT * FROM {table} WHERE project = ? ORDER BY id", (project,))]
        sprints={row["id"]:row for row in data["sprints"]}
        for entry in connection.execute("""SELECT r.* FROM sprint_reviews r JOIN sprints s ON r.sprint=s.id
                WHERE s.project=?""",(project,)):
            sprints[entry["sprint"]].update(capacity=entry["capacity"],retro=entry["retro"])
        for task in data["tasks"]:
            task["comments"] = []
            task["attachments"] = []
            task["worklogs"] = []
        tasks = {task["id"]: task for task in data["tasks"]}
        for row in connection.execute("SELECT w.* FROM worklogs w JOIN tasks t ON w.task=t.id WHERE t.project=? ORDER BY w.id",(project,)):
            tasks[row["task"]]["worklogs"].append(dict(row))
        for row in connection.execute("SELECT c.* FROM comments c JOIN tasks t ON t.id = c.task WHERE t.project = ? ORDER BY c.id", (project,)):
            tasks[row["task"]]["comments"].append(dict(row))
        for row in connection.execute("SELECT a.* FROM attachments a JOIN tasks t ON t.id = a.task WHERE t.project = ? ORDER BY a.name", (project,)):
            tasks[row["task"]]["attachments"].append(row["name"])
        return data

    def _attachment(self, value, *, allow_missing=False) -> str:
        value = _text(value, 120, "Attachment name", True)
        target = self.assets / value
        if value.startswith(".") or "/" in value or "\\" in value or self.assets.is_symlink() or target.is_symlink() or (not allow_missing and not target.is_file()):
            raise ValueError("The attachment could not be found in this vault.")
        return value

    @staticmethod
    def _import_timestamp(value):
        if not value:
            return _timestamp()
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError("Invalid project timestamp.")
        try:
            timestamp = datetime.fromisoformat(value)
            if timestamp.tzinfo is None:
                raise ValueError()
            return timestamp.astimezone(timezone.utc).isoformat(timespec="seconds")
        except ValueError as error:
            raise ValueError("Invalid project timestamp.") from error

    def _import(self, connection, source, *, template=False, name=None):
        if not isinstance(source, dict):
            raise ValueError("Choose an exported project.")
        tasks, milestones, sprints = (source.get(key, []) for key in ("tasks", "milestones", "sprints"))
        if any(not isinstance(rows, list) or len(rows) > 1500 or not all(isinstance(row, dict) for row in rows)
               for rows in (tasks, milestones, sprints)):
            raise ValueError("Invalid or oversized project data.")
        project = self._create(connection, {**source, "name": name or source.get("name", "")})
        presets=source.get("issue_templates",[])
        if not isinstance(presets,list) or len(presets)>100 or any(not isinstance(i,dict) for i in presets):
            raise ValueError("Invalid issue templates.")
        for preset in presets:
            self._save_issue_template(connection,project,preset.get("name"),preset.get("task"))
        if "workflow" in source:
            config=source["workflow"]
            if not isinstance(config,dict):
                raise ValueError("Invalid workflow.")
            project_rules.save(connection,project,config.get("rules",{}),0)
        lanes=source.get('lanes',[])
        if not isinstance(lanes,list) or len(lanes)>30 or not all(isinstance(lane,dict) for lane in lanes):
            raise ValueError('Invalid project statuses.')
        for lane in lanes:
            project_lanes.change(self,connection,project,dict(name=lane.get('name'),state=lane.get('state')))
        milestones_by_id, sprints_by_id, tasks_by_id = {}, {}, {}
        for rows, kind, lookup in ((milestones, "milestone", milestones_by_id), (sprints, "sprint", sprints_by_id)):
            for row in rows:
                if template and kind=="sprint":
                    row={**row,"retro":""}
                original = _id(row.get("id"))
                if original in lookup:
                    raise ValueError("Duplicate project identifiers.")
                lookup[original] = self._named_item(connection, project, kind, {**row, "id": None})
        for task in tasks:
            original = _id(task.get("id"))
            if original in tasks_by_id:
                raise ValueError("Duplicate task identifiers.")
            values = self._task_values(connection, project, {
                **task, "parent": None, "milestone": milestones_by_id.get(task.get("milestone")),
                "sprint": sprints_by_id.get(task.get("sprint")),
                "status": "backlog" if template else task.get("status", "backlog"),
            })
            done = self._import_timestamp(task.get("completed")) if values[2] == "done" else None
            current = self._insert_task(connection, project, values, done)
            tasks_by_id[original] = current
            connection.execute("INSERT INTO task_details(task,uid) VALUES (?,?)",(current,str(uuid.uuid4())))
            self._details(connection,current,task)
            if not template:
                project_lanes.assign(connection,project,current,values[2],task)
            self._issue(connection,current,task)
            if not template:
                logs=task.get("worklogs",[])
                if not isinstance(logs,list) or len(logs)>5000:
                    raise ValueError("Invalid work log.")
                for entry in logs:
                    self._worklog(connection,current,entry,True)
                recurrence_day = task.get("recurrence_day")
                if recurrence_day is not None and (type(recurrence_day) is not int or not 1 <= recurrence_day <= 31):
                    raise ValueError("Invalid imported recurrence day.")
                connection.execute("UPDATE tasks SET created = ?, repeated = ?, recurrence_day = ? WHERE id = ?",
                    (self._import_timestamp(task.get("created")), int(bool(task.get("repeated"))), recurrence_day, current))
        for task in tasks:
            current = tasks_by_id[task["id"]]
            self._relationships(connection,project,current,task.get("relationships",[]),tasks_by_id)
            if task.get("parent") is not None:
                parent = tasks_by_id.get(_id(task["parent"]))
                if parent is None:
                    raise ValueError("Imported subtask has no project parent.")
                connection.execute("UPDATE tasks SET parent = ? WHERE id = ?", (parent, current))
            dependencies = task.get("dependencies", [])
            if not isinstance(dependencies, list) or len(dependencies) > 100:
                raise ValueError("Invalid imported dependency list.")
            for dependency in dict.fromkeys(_id(value) for value in dependencies):
                if dependency not in tasks_by_id or dependency == task["id"]:
                    raise ValueError("Imported dependency has no matching project task.")
                connection.execute("INSERT INTO dependencies VALUES (?,?)", (current, tasks_by_id[dependency]))
            if template:
                continue
            comments, attachments = task.get("comments", []), task.get("attachments", [])
            if (not isinstance(comments, list) or len(comments) > 1000
                    or any(not isinstance(comment, dict) for comment in comments)
                    or not isinstance(attachments, list) or len(attachments) > 1000):
                raise ValueError("Invalid imported comments or attachments.")
            for comment in comments:
                body = _text(comment.get("body", ""), 6000, "Comment", True)
                connection.execute("INSERT INTO comments(task, body, created) VALUES (?,?,?)", (current, body, self._import_timestamp(comment.get("created"))))
            for attachment in attachments:
                stored = self._attachment(attachment, allow_missing=True)
                connection.execute("INSERT OR IGNORE INTO attachments VALUES (?,?)", (current, stored))
        validate_task_graph(self._tasks(connection, project))
        if not template:
            history = source.get("activity", [])
            if not isinstance(history, list) or len(history) > 3000:
                raise ValueError("Invalid project activity data.")
            for event in reversed(history):
                if not isinstance(event, dict):
                    raise ValueError("Invalid project activity entry.")
                connection.execute("INSERT INTO activity(project,happened,summary) VALUES (?,?,?)",
                    (project, self._import_timestamp(event.get("happened")),
                     _text(event.get("summary", ""), 1000, "Activity text", True)))
            self._log(connection, project, "Imported project")
        return project

    def decisions(self,room,data):
        import hashlib
        project=_id(data.get("project"))
        tasks=data.get("tasks")
        note=_text(data.get("note",""),1000,"Source note")
        if not isinstance(tasks,list) or not 1<=len(tasks)<=100:
            raise ValueError("Choose 1–100 decisions.")
        created=0
        with self.transaction() as db:
            self._require(db,"projects",project)
            db.execute("""CREATE TABLE IF NOT EXISTS meeting_decisions(
                room TEXT, project INTEGER, fingerprint TEXT, task INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
                PRIMARY KEY(room,project,fingerprint))""")
            for row in tasks:
                if not isinstance(row,dict):
                    raise ValueError("Invalid decision.")
                title=_text(row.get("title"),180,"Decision",True)
                assignee=_text(row.get("assignee",""),100,"Assignee")
                fingerprint=hashlib.sha256(json.dumps([title,assignee]).encode()).hexdigest()
                source=(room,project,fingerprint)
                if db.execute("SELECT 1 FROM meeting_decisions WHERE room=? AND project=? AND fingerprint=?",source).fetchone():
                    continue
                description="Meeting room "+room+("\n[["+note+"]]" if note else "")
                task=self._store_task(db,project,dict(title=title,assignee=assignee,description=description,labels=["Meet"]))
                db.execute("INSERT INTO meeting_decisions VALUES (?,?,?,?)",(*source,task))
                created+=1
        return {"created":created,"existing":len(tasks)-created}

    def from_message(self, rooms, room, data):
        message = _id(data.get("id"))
        project = _id(data.get("project"))
        row = rooms.execute("SELECT body,name,revision FROM messages WHERE room=? AND id=?", (room,message)).fetchone()
        if not row or not row["body"] or row["revision"] != data.get("revision"):
            raise ValueError("Message changed or unavailable.")
        with self.transaction() as db:
            self._require(db, "projects", project)
            db.execute("""CREATE TABLE IF NOT EXISTS message_tasks(
                room TEXT, message INTEGER, project INTEGER, task INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
                PRIMARY KEY(room,message,project))""")
            source = (room,message,project)
            prior = db.execute("SELECT task FROM message_tasks WHERE room=? AND message=? AND project=?",source).fetchone()
            if prior:
                return {"id":prior[0],"created":False}
            task = self._store_task(db,project,{
                "title":row["body"].splitlines()[0][:180], "assignee":data.get("assignee",""),
                "description":f'{row["body"]}\n\nConnect · {row["name"]} · {room} / #{message}',
                "labels":["Connect"]})
            db.execute("INSERT INTO message_tasks VALUES (?,?,?,?)",(*source,task))
            return {"id":task,"created":True}

    def action(self, data: dict) -> dict:
        action = data.get("action")
        if action in ("preview_issue_csv","import_issue_csv"):
            from .issue_csv import parse
            source,summary=parse(data.get("csv"),data.get("name"))
            if action=="preview_issue_csv":
                return summary
            with self.transaction() as connection:
                return {"id":self._import(connection,source)}
        with self.transaction() as connection:
            if action in ("portfolio_directory","portfolio_policy","portfolio_create","portfolio_remove","portfolio_rename","portfolio_assign"):
                return project_portfolio.update(self,connection,data)
            if action=="portfolio":
                portfolio = project_portfolio.enrich(connection,[dict(r) for r in connection.execute("""SELECT p.id,p.name,count(t.id) total,
                    sum(CASE WHEN t.status='done' THEN 1 ELSE 0 END) finished,
                    sum(CASE WHEN t.status!='done' THEN t.points ELSE 0 END) remaining,
                    sum(CASE WHEN t.status!='done' AND t.assignee='' THEN 1 ELSE 0 END) unassigned,
                    sum(CASE WHEN t.status!='done' AND t.due!='' AND t.due<? THEN 1 ELSE 0 END) overdue,
                    min(CASE WHEN t.status!='done' AND t.due!='' THEN t.due END) next_due,
                    sum(CASE WHEN t.status!='done' AND EXISTS(SELECT 1 FROM dependencies d
                        JOIN tasks req ON req.id=d.prerequisite WHERE d.task=t.id AND req.status!='done')
                        THEN 1 ELSE 0 END) blocked FROM projects p LEFT JOIN tasks t ON t.project=p.id
                    GROUP BY p.id ORDER BY p.name""",(date.today().isoformat(),))])
                return project_sla.report(connection,portfolio,int(datetime.now(timezone.utc).timestamp()))
            if action == "list":
                projects = [dict(row) for row in connection.execute("SELECT * FROM projects ORDER BY id DESC")]
                templates = [dict(row) for row in connection.execute("SELECT id, name FROM templates ORDER BY name")]
                return {"projects": projects, "templates": templates}
            if action == "create":
                return {"id": self._create(connection, data)}
            if action == "import":
                return {"id": self._import(connection, data.get("document"))}
            if action == "instantiate":
                source = self._require(connection, "templates", data.get("template"))["source"]
                name = _text(data.get("name", ""), 100, "Project name", True)
                return {"id": self._import(connection, json.loads(source), template=True, name=name)}
            project = _id(data.get("project"))
            self._require(connection, "projects", project)
            if action in ("deployment_record","deployment_key","deployments"):
                return project_deployments.action(self,connection,project,data)
            if action in ("save_lane","remove_lane"):
                return project_lanes.change(self,connection,project,data)
            if action=="resolution_target":
                return project_sla.configure(self,connection,project,data)
            if action=="recurrence_preview":
                start=_date(data.get("due"))
                cadence=data.get("recurrence")
                if not start or cadence not in ("daily","weekly","monthly"):
                    raise ValueError("Choose a due date and recurrence.")
                anchor=date.fromisoformat(start).day
                if data.get("id") is not None:
                    prior=self._require(connection,"tasks",data["id"],project)
                    if prior["due"]==start and prior["recurrence"]==cadence:
                        anchor=prior["recurrence_day"] or anchor
                dates=[]
                for _ in range(6):
                    try:
                        next_date=date.fromisoformat(_advance(start,cadence))
                    except OverflowError:
                        break
                    if cadence=="monthly":
                        next_date=next_date.replace(day=min(anchor,monthrange(next_date.year,next_date.month)[1]))
                    start=next_date.isoformat()
                    dates.append(start)
                return dates
            if action=="save_issue_template":
                task=self._require(connection,"tasks",data.get("id"),project)
                if _id(data.get("revision"))!=task["revision"]:
                    raise ValueError("Issue changed. Reload before creating the template.")
                source=next(row for row in self._tasks(connection,project) if row["id"]==task["id"])
                self._save_issue_template(connection,project,data.get("name"),source,data.get("version",0))
                return {"ok":True}
            if action=="delete_issue_template":
                name=_text(data.get("name"),100,"Template name",True)
                version=_id(data.get("version"))
                if not connection.execute("DELETE FROM issue_templates WHERE project=? AND name=? AND revision=?",
                                          (project,name,version)).rowcount:
                    raise ValueError("Template changed or removed. Reload the project.")
                self._log(connection,project,"Deleted issue template "+name)
                return {"ok":True}
            if action=="sprint_metrics":
                from .sprint_metrics import history
                return history(connection,project,_id(data.get("id")))
            if action=="reschedule_tasks":
                changes=data.get("changes")
                if not isinstance(changes,list) or not 1<=len(changes)<=1500:
                    raise ValueError("Select between 1 and 1500 tasks.")
                seen=set()
                for row in changes:
                    if not isinstance(row,dict):
                        raise ValueError("Invalid task schedule.")
                    key=_id(row.get("id"))
                    task=self._require(connection,"tasks",key,project)
                    if key in seen or type(row.get("revision"))!=int or row["revision"]!=task["revision"]:
                        raise ValueError("Repeated or changed issue. Reload before rescheduling.")
                    seen.add(key)
                    start,due=_date(row.get("start")),_date(row.get("due"))
                    if not (start or due) or (not due and task["recurrence"]) or (start and due and due<start):
                        raise ValueError("Enter a deadline on or after the start date.")
                    if start==task["start"] and due==task["due"]:
                        continue
                    connection.execute("UPDATE tasks SET start=?,due=?,revision=revision+1 WHERE project=? AND id=?",
                                       (start,due,project,key))
                    self._event(connection,key,"Rescheduled "+(start or "unspecified start")+" to "+(due or "unspecified deadline"))
                    self._log(connection,project,f"Rescheduled #{key} to {due or start}")
                return {"ok":True}
            if action=="flow":
                return [dict(r) for r in connection.execute("""SELECT f.task,f.status,f.at FROM task_flow f
                    JOIN tasks t ON t.id=f.task WHERE t.project=? ORDER BY f.id""",(project,))]
            if action in ("planner","task_history","plan_task","receive_tasks"):
                return self._planner(connection,project,data)
            if action == "compress_attachment":
                from .media import encode
                task = _id(data.get("id"))
                self._require(connection, "tasks", task, project)
                name = self._attachment(data.get("name"))
                if not connection.execute("SELECT 1 FROM attachments WHERE task=? AND name=?", (task,name)).fetchone():
                    raise ValueError("Select an attached image.")
                body, stats = encode(self.assets / name, quality=data.get("quality",82))
                if stats["output"] >= stats["input"]:
                    raise ValueError("No size reduction. Try lower quality.")
                output = "optimized-" + uuid.uuid4().hex + ".webp"
                with (self.assets / output).open("xb") as stream:
                    stream.write(body)
                connection.execute("INSERT INTO attachments VALUES (?,?)",(task,output))
                self._event(connection,task,"Compressed attachment "+name)
                self._log(connection, project, f"Compressed attachment on task #{task}")
                return dict(stats,name=output)
            if action == "load":
                state = self._document(connection, project)
                state["watches"]=[dict(r) for r in connection.execute("""SELECT w.task,w.serial,w.serial-w.seen unread,
                    (SELECT summary FROM task_history h WHERE h.task=w.task ORDER BY h.rowid DESC LIMIT 1) latest
                    FROM issue_watches w JOIN tasks t ON t.id=w.task WHERE t.project=? ORDER BY unread DESC,w.task""",(project,))]
                revisions={r[0]:r[1] for r in connection.execute("""SELECT c.id,count(*) FROM comment_revisions r
                    JOIN comments c ON c.id=r.comment JOIN tasks t ON t.id=c.task WHERE t.project=? GROUP BY c.id""",(project,))}
                for item in state["tasks"]:
                    for comment in item["comments"]:
                        comment["revision"]=revisions.get(comment["id"],0)
                state["activity"] = [dict(row) for row in connection.execute(
                    "SELECT happened, summary FROM activity WHERE project = ? ORDER BY id DESC LIMIT 100", (project,))]
                state["schedule"] = schedule_tasks(state["tasks"])
                state["approvals"]=[dict(row) for row in connection.execute("""SELECT r.*,t.title,t.status
                    FROM transition_requests r JOIN tasks t ON t.id=r.task WHERE t.project=? ORDER BY r.id""",(project,))]
                return state
            if action == "export":
                state = self._document(connection, project)
                state["activity"] = [dict(row) for row in connection.execute(
                    "SELECT happened, summary FROM activity WHERE project = ? ORDER BY id DESC LIMIT 3000", (project,))]
                return {"project": state}
            if action == "edit":
                name, description = self._project_values(data)
                connection.execute("UPDATE projects SET name = ?, description = ? WHERE id = ?", (name, description, project))
                self._log(connection, project, "Updated project details")
                return {"ok": True}
            if action == "delete_project":
                connection.execute("DELETE FROM projects WHERE id = ?", (project,))
                return {"ok": True}
            if action == "template":
                name = _text(data.get("name", ""), 100, "Template name", True)
                source = self._document(connection, project)
                connection.execute("INSERT INTO templates(name, source) VALUES (?,?)", (name, json.dumps(source)))
                return {"ok": True}
            if action == "log_time":
                task=_id(data.get("id"))
                self._require(connection,"tasks",task,project)
                if connection.execute("SELECT count(*) FROM worklogs WHERE task=?",(task,)).fetchone()[0]>=5000:
                    raise ValueError("Work log limit reached.")
                self._worklog(connection,task,data)
                self._log(connection,project,f"Logged {data['minutes']} minutes on task #{task}")
                return {"ok":True}
            if action == "review_transition":
                request=_id(data.get("request"))
                decision=data.get("decision")
                row=connection.execute("""SELECT r.* FROM transition_requests r JOIN tasks t ON t.id=r.task
                    WHERE r.id=? AND t.project=? AND r.revision=t.revision""",(request,project)).fetchone()
                if not row or decision not in ("approve","reject"):
                    raise ValueError("Invalid decision or outdated request. Refresh this project.")
                task=row["task"]
                if decision=="approve":
                    current=next(item for item in self._tasks(connection,project) if item["id"]==task)
                    current["status"]=row["destination"]
                    self._store_task(connection,project,current,task)
                connection.execute("DELETE FROM transition_requests WHERE id=?",(request,))
                detail=f"{decision}d transition to {row['destination']} requested by {row['requester']}"
                self._event(connection,task,detail)
                self._log(connection,project,f"Task #{task} {detail}")
                return {"ok":True}
            if action=="workflow_library":
                return [dict(name=r[0],version=r[1],rules=json.loads(r[2])) for r in
                        connection.execute("SELECT name,version,rules FROM workflow_library ORDER BY name")]
            if action in ("store_workflow","remove_workflow"):
                name=_text(data.get("name"),100,"Workflow name",True)
                saved=connection.execute("SELECT version FROM workflow_library WHERE name=?",(name,)).fetchone()
                if data.get("version")!=(saved[0] if saved else None):
                    raise ValueError("Template changed. Refresh the library.")
                if action=="remove_workflow":
                    if not saved:
                        raise ValueError("Workflow template no longer exists.")
                    connection.execute("DELETE FROM workflow_library WHERE name=?",(name,))
                else:
                    if not saved and connection.execute("SELECT count(*) FROM workflow_library").fetchone()[0]>=100:
                        raise ValueError("Remove a template before adding another.")
                    rules=data.get("rules")
                    project_rules.validate(rules)
                    connection.execute("INSERT OR REPLACE INTO workflow_library VALUES(?,?,?)",
                                       (name,uuid.uuid4().hex,json.dumps(rules)))
                self._log(connection,project,("Removed" if action=="remove_workflow" else "Stored")+" workflow template "+name)
                return {"ok":True}
            if action == "save_workflow":
                project_rules.save(connection,project,data.get("rules"),data.get("revision"))
                self._log(connection,project,"Changed workflow rules")
                return {"ok":True}
            if action == "bulk_update":
                changes, selected = data.get("changes"), data.get("selected")
                if not isinstance(selected,list) or not 1<=len(selected)<=100:
                    raise ValueError("Select 1–100 tasks.")
                if not isinstance(changes,dict) or not changes or set(changes)-{"status","assignee","priority","sprint","due",
                        "milestone","issue_type","points","estimate_minutes","add_label","remove_label",
                        "add_collaborator","remove_collaborator"}:
                    raise ValueError("Choose supported bulk changes.")
                tasks = {task["id"]:task for task in self._tasks(connection,project)}
                for ref in selected:
                    if not isinstance(ref,dict):
                        raise ValueError("Invalid task selection.")
                    task = tasks.pop(_id(ref.get("id")),None)
                    if not task or _id(ref.get("revision")) != task["revision"]:
                        raise ValueError("Selection changed. Reload the project.")
                    self._store_task(connection,project,self._bulk_changes(task,changes),task["id"])
                return {"updated":len(selected)}
            if action == "save_task":
                return {"id": self._store_task(connection, project, data.get("task"), _id(data.get("id"), optional=True))}
            if action in ("milestone", "sprint"):
                return {"id": self._named_item(connection, project, action, data)}
            if action in ("delete_milestone", "delete_sprint"):
                entity = "milestones" if action == "delete_milestone" else "sprints"
                row = self._require(connection, entity, data.get("id"), project)
                connection.execute(f"DELETE FROM {entity} WHERE id = ?", (row["id"],))
                self._log(connection, project, "Removed " + row["name"])
                return {"ok": True}
            task = self._require(connection, "tasks", data.get("id"), project)
            if action=="attach_files":
                names=data.get("names")
                if not isinstance(names,list) or not 1<=len(names)<=30:
                    raise ValueError("Select 1 to 30 files.")
                added=[]
                for name in dict.fromkeys(self._attachment(value) for value in names):
                    if connection.execute("INSERT OR IGNORE INTO attachments VALUES (?,?)",(task["id"],name)).rowcount:
                        self._event(connection,task["id"],"Attached "+name)
                        added.append(name)
                if added:
                    self._log(connection,project,f"Attached {len(added)} files to #{task['id']}")
                return {"added":added}
            if action in ("watch","watch_seen"):
                if action=="watch":
                    if type(data.get("enabled"))!=bool:
                        raise ValueError("Choose a watch setting.")
                    if data["enabled"]:
                        connection.execute("INSERT OR IGNORE INTO issue_watches(task) VALUES(?)",(task["id"],))
                    else:
                        connection.execute("DELETE FROM issue_watches WHERE task=?",(task["id"],))
                else:
                    serial=data.get("serial")
                    if type(serial)!=int or not 0<=serial<2**53 or not connection.execute(
                            "UPDATE issue_watches SET seen=max(seen,?) WHERE task=? AND serial>=?",
                            (serial,task["id"],serial)).rowcount:
                        raise ValueError("Watch changed. Reload the project.")
                return {"ok":True}
            if action in ("edit_comment","delete_comment","comment_history"):
                key=_id(data.get("comment"))
                comment=connection.execute("SELECT * FROM comments WHERE task=? AND id=?",(task["id"],key)).fetchone()
                if not comment:
                    raise ValueError("Comment unavailable.")
                if action=="comment_history":
                    return [dict(r) for r in connection.execute(
                        "SELECT revision,body,changed FROM comment_revisions WHERE comment=? ORDER BY revision DESC",(key,))]
                revision=connection.execute("SELECT count(*) FROM comment_revisions WHERE comment=?",(key,)).fetchone()[0]
                if (type(data.get("revision"))!=int or revision!=data["revision"]
                        or data.get("original")!=comment["body"] or data.get("created")!=comment["created"]):
                    raise ValueError("Comment changed. Reload before continuing.")
                if action=="edit_comment":
                    text=_text(data.get("body"),6000,"Comment",True)
                    if revision>=100:
                        raise ValueError("Comment revision limit reached.")
                    if text==comment["body"]:
                        return {"ok":True}
                    connection.execute("INSERT INTO comment_revisions VALUES(?,?,?,?)",(key,revision+1,comment["body"],_timestamp()))
                    connection.execute("UPDATE comments SET body=? WHERE id=?",(text,key))
                    summary="Edited comment #"+str(key)
                else:
                    connection.execute("DELETE FROM comments WHERE id=?",(key,))
                    summary="Deleted comment #"+str(key)
                self._event(connection,task["id"],summary)
                self._log(connection,project,summary+" on "+task["title"])
                return {"ok":True}
            if action == "delete_task":
                connection.execute("DELETE FROM tasks WHERE id = ?", (task["id"],))
                self._log(connection, project, "Deleted task " + task["title"])
            elif action == "comment":
                body = _text(data.get("body", ""), 6000, "Comment", True)
                connection.execute("INSERT INTO comments(task, body, created) VALUES (?,?,?)", (task["id"], body, _timestamp()))
                self._event(connection,task["id"],"Added a comment")
                self._log(connection, project, "Commented on " + task["title"])
            elif action in ("attach", "detach"):
                name = self._attachment(data.get("name")) if action == "attach" else _text(data.get("name"), 120, "Attachment name", True)
                if action == "attach":
                    connection.execute("INSERT OR IGNORE INTO attachments VALUES (?,?)", (task["id"], name))
                else:
                    connection.execute("DELETE FROM attachments WHERE task = ? AND name = ?", (task["id"], name))
                self._event(connection,task["id"],("Attached " if action=="attach" else "Detached ")+name)
                self._log(connection, project, f"Changed attachments on {task['title']}")
            else:
                raise ValueError("Unknown project action.")
            return {"ok": True}

    def resolution_alerts(self, now):
        if not self.database.is_file():
            return []
        with self.transaction() as connection:
            return project_sla.tick(self,connection,int(now.timestamp()))

    def due_items(self, now: datetime) -> list[dict]:
        if not self.database.is_file():
            return []
        limit = now.date() if now.hour >= 9 else now.date() - timedelta(days=1)
        with self.transaction() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT tasks.id, tasks.title, tasks.due, projects.name AS project_name "
                "FROM tasks JOIN projects ON projects.id = tasks.project "
                "WHERE notify_due = 1 AND status != 'done' AND due != '' AND due <= ? ORDER BY tasks.due,tasks.id",
                (limit.isoformat(),),
            )]

    def asset_names(self) -> set[str]:
        if not self.database.is_file():
            return set()
        with self.transaction() as connection:
            return {row[0] for row in connection.execute("SELECT DISTINCT name FROM attachments")}
