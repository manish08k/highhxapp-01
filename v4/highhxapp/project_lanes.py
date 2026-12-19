"""Custom board statuses retain the core workflow state for older clients."""


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS project_lanes(
        project INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, normalized TEXT NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY(project,name),UNIQUE(project,normalized))""")
    db.execute("""CREATE TABLE IF NOT EXISTS task_lanes(
        task INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        project INTEGER NOT NULL, name TEXT NOT NULL,
        FOREIGN KEY(project,name) REFERENCES project_lanes(project,name) ON UPDATE CASCADE)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS reset_lane AFTER UPDATE OF status ON tasks
        WHEN OLD.status!=NEW.status BEGIN DELETE FROM task_lanes WHERE task=NEW.id; END""")


def change(store,db,project,data):
    from .project_store import _text, STATUSES
    name=_text(data.get('name'),50,'Status',True)
    old=data.get('previous')
    state=data.get('state')
    if state not in STATUSES or not name.isprintable():
        raise ValueError('Choose a workflow state and printable status name.')
    if data.get('action')=='remove_lane':
        if db.execute('SELECT 1 FROM task_lanes WHERE project=? AND name=?',(project,name)).fetchone():
            raise ValueError('Move all issues out of this status before removing it.')
        if not db.execute('DELETE FROM project_lanes WHERE project=? AND name=? AND state=?',
                          (project,name,state)).rowcount:
            raise ValueError('Status changed. Reload the project.')
        store._log(db,project,'Removed status '+name)
        return {'ok':True}
    if name.casefold() in ('backlog','todo','to do','doing','in progress','done') or db.execute(
            'SELECT 1 FROM project_lanes WHERE project=? AND normalized=? AND name!=?',
            (project,name.casefold(),_text(old or '',50,'Previous status'))).fetchone():
        raise ValueError('Choose a unique status name.')
    if old is None:
        if db.execute('SELECT count(*) FROM project_lanes WHERE project=?',(project,)).fetchone()[0]>=30:
            raise ValueError('A project supports 30 custom statuses.')
        db.execute('INSERT INTO project_lanes VALUES(?,?,?,?)',(project,name,name.casefold(),state))
    else:
        if not isinstance(old,str) or not db.execute(
                'UPDATE project_lanes SET name=?,normalized=? WHERE project=? AND name=? AND state=?',
                (name,name.casefold(),project,old,state)).rowcount:
            raise ValueError('Status changed. Reload the project.')
        db.execute('UPDATE tasks SET revision=revision+1 WHERE id IN (SELECT task FROM task_lanes WHERE project=? AND name=?)',
                   (project,name))
    store._log(db,project,'Saved status '+name+' under '+state)
    return {'ok':True}


def assign(db,project,task,state,data):
    if 'lane' not in data:
        return
    name=data['lane']
    if name is None:
        db.execute('DELETE FROM task_lanes WHERE task=?',(task,))
        return
    if not isinstance(name,str) or not db.execute(
            'SELECT 1 FROM project_lanes WHERE project=? AND name=? AND state=?',(project,name,state)).fetchone():
        raise ValueError('Status unavailable for this workflow state. Reload the project.')
    db.execute('INSERT OR REPLACE INTO task_lanes VALUES(?,?,?)',(task,project,name))
