"""Elapsed-hour resolution targets, evaluated by the desktop reminder worker."""
import uuid


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS resolution_targets(
        project INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        hours INTEGER NOT NULL, warning INTEGER NOT NULL, escalate INTEGER NOT NULL,
        version TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS resolution_actions(
        task INTEGER REFERENCES tasks(id) ON DELETE CASCADE, version TEXT NOT NULL,
        PRIMARY KEY(task,version))""")


def configure(store, db, project, data):
    hours, warning, escalate = (data.get(k) for k in ('hours','warning','escalate'))
    if (type(hours) is not int or not 0 <= hours <= 87600 or type(warning) is not int
            or not 0 <= warning <= max(0,hours-1) or type(escalate) is not bool
            or (not hours and escalate)):
        raise ValueError('Choose a whole-hour target and a shorter warning period.')
    old = db.execute('SELECT version FROM resolution_targets WHERE project=?',(project,)).fetchone()
    if data.get('version') != (old[0] if old else None):
        raise ValueError('Resolution target changed. Refresh portfolio.')
    db.execute('INSERT OR REPLACE INTO resolution_targets VALUES(?,?,?,?,?)',
               (project,hours,warning,escalate,uuid.uuid4().hex))
    store._log(db,project,f'Resolution target {hours}h, warning {warning}h, urgent escalation {escalate}')
    return {'ok':True}


def report(db, rows, now):
    projects = {r['id']:r for r in rows}
    for target in db.execute('SELECT * FROM resolution_targets'):
        projects[target['project']]['sla'] = dict(target,late=0,onTime=0,open=0,breached=0,warningCount=0,next=None)
    for task in db.execute("""SELECT t.project,t.status,strftime('%s',t.created)+s.hours*3600 deadline,
            CAST(strftime('%s',t.completed) AS INTEGER) finished
            FROM tasks t JOIN resolution_targets s ON s.project=t.project WHERE s.hours>0"""):
        sla = projects[task['project']]['sla']
        deadline = task['deadline']
        if deadline is None:
            continue
        if task['status']=='done':
            if task['finished'] is not None:
                sla['late' if task['finished']>deadline else 'onTime'] += 1
        else:
            sla['open'] += 1
            if deadline<=now:
                sla['breached'] += 1
            else:
                sla['next'] = min(sla['next'] or deadline,deadline)
                if deadline-now<=sla['warning']*3600:
                    sla['warningCount'] += 1
    return rows


def tick(store, db, now):
    alerts = []
    for row in db.execute("""SELECT t.id,t.title,t.priority,p.name,s.version,s.escalate,
        strftime('%s',t.created)+s.hours*3600 deadline
        FROM resolution_targets s JOIN tasks t ON t.project=s.project JOIN projects p ON p.id=t.project
        WHERE s.hours>0 AND t.status!='done' AND strftime('%s',t.created)+(s.hours-s.warning)*3600<=?
        ORDER BY deadline,t.id""",(now,)).fetchall():
        overdue = row['deadline']<=now
        if overdue and row['escalate'] and db.execute(
                'INSERT OR IGNORE INTO resolution_actions VALUES(?,?)',(row['id'],row['version'])).rowcount:
            if row['priority']!='urgent':
                db.execute("UPDATE tasks SET priority='urgent',revision=revision+1 WHERE id=?",(row['id'],))
                store._event(db,row['id'],'Resolution target missed. Automatically escalated to urgent.')
        phase = 'breached' if overdue else 'approaching'
        alerts.append(dict(key=f"sla:{row['id']}:{row['version']}:{phase}", title=row['title'],
                           message=row['name']+' · SLA '+phase, deadline=row['deadline']))
    return alerts
