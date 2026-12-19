"""Project-scoped, append-only deployment events."""
import hashlib
import re
import secrets
from .issue_sources import normalize


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS deployment_keys(
        project INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        digest TEXT UNIQUE, revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS deployment_events(
        id INTEGER PRIMARY KEY, project INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        event TEXT NOT NULL, environment TEXT NOT NULL, release TEXT NOT NULL,
        result TEXT NOT NULL, link TEXT NOT NULL, received TEXT NOT NULL,
        UNIQUE(project,event))""")


def record(store,db,project,data):
    from .project_store import _timestamp
    if not isinstance(data,dict):
        raise ValueError('Expected a deployment object.')
    values=[]
    for key in ('event','environment','release'):
        value=data.get(key)
        if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./:+-]{0,119}',value):
            raise ValueError('Check deployment '+key+'.')
        values.append(value)
    if data.get('result') not in ('started','succeeded','failed','rolled-back','cancelled'):
        raise ValueError('Invalid deployment status.')
    link=data.get('link','')
    values.extend([data['result'],normalize([link])[0] if link!='' else ''])
    prior=db.execute("""SELECT event,environment,release,result,link FROM deployment_events
        WHERE project=? AND event=?""",(project,values[0])).fetchone()
    if prior:
        if list(prior)!=values:
            raise ValueError('Event ID already used for another deployment.')
        return {'duplicate':True}
    db.execute("""INSERT INTO deployment_events(project,event,environment,release,result,link,received)
        VALUES(?,?,?,?,?,?,?)""",(project,*values,_timestamp()))
    store._log(db,project,'Deployment '+values[1]+' '+values[2]+' '+values[3])
    return {'duplicate':False}


def incoming(root,token,data):
    from .project_store import ProjectStore
    if not re.fullmatch(r'dep_[A-Za-z0-9_-]{43}',token):
        raise ValueError('Invalid token.')
    store=ProjectStore(root)
    if not store.database.is_file():
        raise ValueError('Unavailable.')
    with store.transaction() as db:
        key=db.execute('SELECT project FROM deployment_keys WHERE digest=?',
                       (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if not key:
            raise ValueError('Invalid token.')
        return record(store,db,key[0],data)


def action(store,db,project,data):
    if data['action']=='deployment_record':
        return record(store,db,project,data)
    key=db.execute('SELECT revision,digest FROM deployment_keys WHERE project=?',(project,)).fetchone()
    revision=key[0] if key else 0
    if data['action']=='deployment_key':
        if type(data.get('enabled')) is not bool or data.get('revision')!=revision:
            raise ValueError('Refresh the deployment settings.')
        token='dep_'+secrets.token_urlsafe(32) if data['enabled'] else None
        digest=hashlib.sha256(token.encode()).hexdigest() if token else None
        db.execute('INSERT OR REPLACE INTO deployment_keys VALUES(?,?,?)',(project,digest,revision+1))
        store._log(db,project,'Deployment webhook '+('key issued' if token else 'revoked'))
        return {'token':token}
    before=data.get('before',2**53)
    if type(before) is not int or not 0<before<=2**53:
        raise ValueError('Invalid deployment cursor.')
    events=[dict(row) for row in db.execute("""SELECT * FROM deployment_events WHERE project=?
        AND id<? ORDER BY id DESC LIMIT 51""",(project,before))]
    return {'revision':revision,'enabled':bool(key and key[1]),'events':events[:50],'more':len(events)>50}
