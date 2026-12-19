"""Local portfolio hierarchy and project release dependencies."""
import sqlite3
import uuid


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS portfolio_nodes(
        id INTEGER PRIMARY KEY AUTOINCREMENT, parent INTEGER REFERENCES portfolio_nodes(id),
        kind TEXT NOT NULL, name TEXT NOT NULL, normalized TEXT NOT NULL)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS portfolio_siblings
        ON portfolio_nodes(ifnull(parent,0),normalized)""")
    db.execute("""CREATE TABLE IF NOT EXISTS portfolio_members(
        project INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        node INTEGER REFERENCES portfolio_nodes(id), revision TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_requirements(
        project INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        prerequisite INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        PRIMARY KEY(project,prerequisite),CHECK(project<>prerequisite))""")
    db.execute("""CREATE TABLE IF NOT EXISTS portfolio_policies(
        node INTEGER PRIMARY KEY REFERENCES portfolio_nodes(id) ON DELETE CASCADE,
        responsible INTEGER NOT NULL, deadline INTEGER NOT NULL, wip INTEGER NOT NULL,
        version INTEGER NOT NULL)""")
    db.execute("""CREATE VIEW IF NOT EXISTS portfolio_violations AS
        SELECT m.project,p.node FROM portfolio_members m
        JOIN portfolio_nodes n ON n.id=m.node
        LEFT JOIN portfolio_nodes parent ON parent.id=n.parent
        JOIN portfolio_policies p ON p.node IN (n.id,n.parent,parent.parent)
        JOIN tasks t ON t.project=m.project AND t.status='doing'
        GROUP BY m.project,p.node
        HAVING (p.wip>0 AND count(*)>p.wip)
            OR (p.responsible=1 AND min(trim(t.assignee))='')
            OR (p.deadline=1 AND min(t.due)='')""")
    for table,events,column in [('tasks',('INSERT','UPDATE OF status,assignee,due,project'),'project'),
                                ('portfolio_members',('INSERT','UPDATE'),'project'),
                                ('portfolio_policies',('INSERT','UPDATE'),'node')]:
        for event in events:
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS check_{table}_{event.split()[0]}
                AFTER {event} ON {table}
                WHEN EXISTS(SELECT 1 FROM portfolio_violations WHERE {column}=NEW.{column})
                BEGIN SELECT RAISE(ABORT,'Portfolio policy conflict'); END""")


def directory(db):
    return [dict(row) for row in db.execute(
        """SELECT n.id,n.parent,n.name,n.kind,p.responsible,p.deadline,p.wip,p.version
           FROM portfolio_nodes n LEFT JOIN portfolio_policies p ON p.node=n.id ORDER BY n.id""")]


def update(store,db,data):
    from .project_store import _id, _text
    action=data['action']
    if action=='portfolio_directory':
        return directory(db)
    node=_id(data.get('node'),optional=True)
    current=db.execute('SELECT * FROM portfolio_nodes WHERE id=?',(node,)).fetchone()
    if node and not current:
        raise ValueError('Group no longer exists. Refresh the portfolio.')
    if action=='portfolio_policy':
        cap=data.get('wip')
        if not current or type(cap) is not int or not 0<=cap<=10000 or any(
                type(data.get(k)) is not bool for k in ('responsible','deadline')):
            raise ValueError('Choose a group, assignment rules and a limit from 0 to 10000.')
        old=db.execute('SELECT version FROM portfolio_policies WHERE node=?',(node,)).fetchone()
        if data.get('version')!=(old[0] if old else None):
            raise ValueError('Policy changed. Refresh and try again.')
        db.execute('INSERT OR REPLACE INTO portfolio_policies VALUES(?,?,?,?,?)',
                   (node,data['responsible'],data['deadline'],cap,old[0]+1 if old else 1))
        return directory(db)
    if action=='portfolio_remove':
        if not current or data.get('expected')!=current['name']:
            raise ValueError('Refresh before removing a group.')
        try:
            db.execute('DELETE FROM portfolio_nodes WHERE id=?',(node,))
        except sqlite3.IntegrityError:
            raise ValueError('Move projects and remove child groups first.') from None
        return directory(db)
    if action in ('portfolio_create','portfolio_rename'):
        name=_text(data.get('name'),100,'Group name',True)
        try:
            if action=='portfolio_create':
                kind={None:'Organization','Organization':'Workspace','Workspace':'Department'}.get(
                    current['kind'] if current else None)
                if not kind:
                    raise ValueError('Departments cannot contain groups.')
                db.execute('INSERT INTO portfolio_nodes(parent,kind,name,normalized) VALUES(?,?,?,?)',
                           (node,kind,name,name.casefold()))
            elif not current or not db.execute(
                'UPDATE portfolio_nodes SET name=?,normalized=? WHERE id=? AND name=?',
                (name,name.casefold(),node,data.get('expected') if isinstance(data.get('expected'),str) else '')).rowcount:
                raise ValueError('Group changed. Refresh before renaming.')
        except sqlite3.IntegrityError:
            raise ValueError('That group name already exists here.') from None
        return directory(db)
    project=_id(data.get('project'))
    store._require(db,'projects',project)
    if current and current['kind']=='Organization':
        raise ValueError('Choose a workspace or department.')
    old=db.execute('SELECT revision FROM portfolio_members WHERE project=?',(project,)).fetchone()
    if data.get('revision')!=(old[0] if old else None):
        raise ValueError('Project links changed. Refresh before editing.')
    links=data.get('requires')
    if not isinstance(links,list) or len(links)>200:
        raise ValueError('Choose up to 200 prerequisites.')
    db.execute('DELETE FROM project_requirements WHERE project=?',(project,))
    for dep in set(_id(x) for x in links):
        store._require(db,'projects',dep)
        if db.execute("""WITH RECURSIVE upstream(id) AS (
            SELECT ? UNION SELECT prerequisite FROM project_requirements JOIN upstream
            ON project_requirements.project=upstream.id)
            SELECT 1 FROM upstream WHERE id=?""",(dep,project)).fetchone():
            raise ValueError('Project links would create a cycle.')
        db.execute('INSERT INTO project_requirements VALUES(?,?)',(project,dep))
    db.execute('INSERT OR REPLACE INTO portfolio_members VALUES(?,?,?)',(project,node,uuid.uuid4().hex))
    store._log(db,project,'Updated portfolio placement and release prerequisites')
    return {'ok':True}


def enrich(db,rows):
    index={r['id']:r for r in rows}
    for row in rows:
        row.update(node=None,revision=None,requires=[])
    for membership in db.execute('SELECT * FROM portfolio_members'):
        index[membership['project']].update(node=membership['node'],revision=membership['revision'])
    for edge in db.execute('SELECT * FROM project_requirements ORDER BY prerequisite'):
        index[edge['project']]['requires'].append(edge['prerequisite'])
    return rows
