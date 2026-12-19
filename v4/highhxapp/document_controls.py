"""Shared-document role floor, compare-and-restore, and revision metadata."""
from time import time
from uuid import uuid4

SCHEMA=(
    "ALTER TABLE rooms ADD COLUMN document_access TEXT NOT NULL DEFAULT 'editor'",
    """CREATE TABLE document_history(room TEXT REFERENCES rooms(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, author TEXT NOT NULL, changed REAL NOT NULL,
        PRIMARY KEY(room,revision))""",
)
ACTIONS=('document_policy','document_versions','document_view','document_restore')


def editable(role,minimum):
    return role=='owner' or (role=='admin' and minimum in ('admin','editor')) or (role=='editor' and minimum=='editor')


def action(store,db,room,actor,data):
    op,key=data['action'],room['id']
    if actor['role']!='owner':
        raise ValueError('Only the workspace owner can inspect or restore previous shared documents.')
    if op=='document_policy':
        minimum=data.get('minimum')
        if minimum not in ('editor','admin','owner') or data.get('previous')!=room['document_access']:
            raise ValueError('Reload the active document policy.')
        db.execute('UPDATE rooms SET document_access=? WHERE id=?',(minimum,key))
        store.log(db,key,actor['name'],'restricted document editing to '+minimum+' or higher')
        return {'minimum':minimum}
    if op=='document_versions':
        return [dict(row) for row in db.execute("""SELECT r.number,h.author,h.changed FROM revisions r
            LEFT JOIN document_history h ON r.room=h.room AND r.number=h.revision
            WHERE r.room=? ORDER BY r.number DESC LIMIT 97""",(key,))]
    revision=data.get('revision')
    if type(revision) is not int or not 0<revision<=room['head']:
        raise ValueError('Choose a saved revision.')
    row=db.execute('SELECT state FROM revisions WHERE room=? AND number=?',(key,revision)).fetchone()
    if not row:
        raise ValueError('Revision no longer retained.')
    doc,text=store.crdt.load(row[0])
    if op=='document_view':
        return {'markdown':str(text),'head':room['head']}
    if type(data.get('head')) is not int or data['head']!=room['head']:
        raise ValueError('Document changed. Preview again before restoring.')
    result=store.edit(db,room,actor,dict(base=room['head'],key=uuid4().hex,markdown=str(text)))
    store.log(db,key,actor['name'],'restored shared revision '+str(revision))
    return {'head':result['head']}


def record(db,key,number,author):
    db.execute('INSERT INTO document_history VALUES(?,?,?,?)',(key,number,author,time()))
    db.execute('DELETE FROM document_history WHERE room=? AND revision<?',(key,number-96))
