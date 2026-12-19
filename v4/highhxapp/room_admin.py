"""Owner-only workspace guest policies, revocation and audit queries."""
from time import time

SCHEMA=(
    """CREATE TABLE space_access(space TEXT PRIMARY KEY REFERENCES spaces(id) ON DELETE CASCADE,
        allow_invites INTEGER NOT NULL DEFAULT 1, allow_workspace INTEGER NOT NULL DEFAULT 1,
        lifetime INTEGER NOT NULL DEFAULT 24, member_limit INTEGER NOT NULL DEFAULT 500)""",
    "ALTER TABLE invitations ADD COLUMN public_id TEXT",
    "UPDATE invitations SET public_id=lower(hex(randomblob(16)))",
    "CREATE UNIQUE INDEX invitation_public_id ON invitations(public_id)",
    "ALTER TABLE members ADD COLUMN joined REAL",
    "ALTER TABLE members ADD COLUMN expires REAL",
    "CREATE INDEX members_expiry ON members(expires)",
)


def access(db,space):
    row=db.execute("SELECT * FROM space_access WHERE space=?",(space,)).fetchone()
    return dict(row,configured=True) if row else dict(allow_invites=1,allow_workspace=1,lifetime=24,member_limit=500,configured=False)


def revoke(db,calls,user):
    calls.revoke(user)
    db.execute("UPDATE attendance SET departed=?,reason='revoked' WHERE actor=? AND departed IS NULL",(time(),user))
    db.execute("DELETE FROM scheduled_posts WHERE author=?",(user,))
    db.execute("DELETE FROM post_receipts WHERE author=?",(user,))
    db.execute("DELETE FROM chat_uploads WHERE author=?",(user,))
    db.execute("DELETE FROM members WHERE id=?",(user,))


def admin(db,calls,room,data):
    space=room["space"]
    action=data["action"]
    if action=="directory":
        removals=db.execute("""SELECT count(*) AS pending, count(CASE WHEN g.attempts>0 THEN 1 END) AS retrying
            FROM sfu_grants g JOIN rooms r ON g.room=r.id WHERE r.space=? AND g.revoked=1""",(space,)).fetchone()
        return dict(policy=access(db,space),removals=dict(removals),members=[dict(row) for row in db.execute("""
            SELECT m.id,m.name,m.role,m.scope,m.seen,m.joined,m.expires,r.title,
            (SELECT active FROM provisioned_users WHERE member=m.id) AS provisioned
            FROM members m JOIN rooms r ON r.id=m.room WHERE r.space=? ORDER BY m.name""",(space,))],
            devices=[dict(row) for row in db.execute("""
            SELECT d.public_id AS id,d.issued,d.method,d.expires,m.name,r.title
            FROM room_devices d JOIN members m ON m.id=d.member JOIN rooms r ON r.id=m.room
            WHERE r.space=? AND d.expires>? ORDER BY d.expires""",(space,time()))],
            invitations=[dict(row) for row in db.execute("""
            SELECT i.public_id AS id,i.role,i.expiry,i.remaining,i.scope,r.title FROM invitations i
            JOIN rooms r ON r.id=i.room WHERE r.space=? AND i.expiry>? ORDER BY i.expiry""",(space,time()))],
            audit=[dict(row) for row in db.execute("""
            SELECT a.id,a.actor,a.action,a.time,r.title FROM activity a JOIN rooms r ON r.id=a.room
            WHERE r.space=? ORDER BY a.id DESC LIMIT 500""",(space,))])
    if action=="space_policy":
        allow,wide,hours,limit=[data.get(k) for k in ("allow_invites","allow_workspace","lifetime","member_limit")]
        if (type(allow) is not bool or type(wide) is not bool or type(hours) is not int
                or not 1<=hours<=8760 or type(limit) is not int or not 1<=limit<=10000):
            raise ValueError("Invalid access policy.")
        db.execute("INSERT OR REPLACE INTO space_access VALUES (?,?,?,?,?)",(space,allow,wide,hours,limit))
        db.execute("""DELETE FROM invitations WHERE room IN (SELECT id FROM rooms WHERE space=?)
                   AND (?=0 OR (scope='workspace' AND ?=0))""",(space,allow,wide))
        return "updated workspace access policy"
    if action=="cancel_invite":
        key=data.get("id")
        if not isinstance(key,str) or len(key)!=32 or not db.execute(
                "DELETE FROM invitations WHERE public_id=? AND room IN (SELECT id FROM rooms WHERE space=?)",(key,space)).rowcount:
            raise ValueError("Invitation unavailable.")
        return "cancelled guest invitation"
    if action=="end_device":
        device=data.get("id")
        if not isinstance(device,str) or len(device)!=32:
            raise ValueError("Choose a device session.")
        row=db.execute("""SELECT d.token FROM room_devices d JOIN members m ON m.id=d.member
                    JOIN rooms r ON r.id=m.room WHERE r.space=? AND d.public_id=?""",(space,device)).fetchone()
        if not row:
            raise ValueError("Device session unavailable.")
        db.execute("DELETE FROM room_devices WHERE public_id=?",(device,))
        calls.logout(row["token"])
        return "ended device session "+device
    if action=="end_sessions":
        key=data.get("id")
        if not isinstance(key,str) or not key:
            raise ValueError("Select a session.")
        users=db.execute("""SELECT m.id FROM members m JOIN rooms r ON m.room=r.id
                         WHERE r.space=? AND (m.id=? OR ?='all')""",(space,key,key)).fetchall()
        if key=="all":
            db.execute("DELETE FROM invitations WHERE room IN (SELECT id FROM rooms WHERE space=?)",(space,))
        elif not users:
            raise ValueError("Session unavailable.")
        for user in users:
            revoke(db,calls,user["id"])
        return f"revoked {len(users)} guest sessions"
    raise ValueError("Unknown access operation.")


def audit_page(db,space,data):
    before=data.get("before",2**63-1)
    start=data.get("start",0)
    end=data.get("end",253402300799)
    term=data.get("query","")
    if (any(type(v)!=int for v in (before,start,end)) or not 0<before<2**63 or
            not 0<=start<end<=253402300799 or not isinstance(term,str) or len(term)>200):
        raise ValueError("Choose a valid audit date range and search phrase.")
    rows=[dict(r) for r in db.execute("""SELECT a.id,a.actor,a.action,a.time,a.room,r.title
           FROM activity a JOIN rooms r ON r.id=a.room
           WHERE r.space=? AND a.id<? AND a.time>=? AND a.time<?
             AND instr(lower(a.actor||' '||a.action||' '||r.title),lower(?))>0
           ORDER BY a.id DESC LIMIT 201""",(space,before,start,end,term.strip()))]
    return {"rows":rows[:200],"next":rows[199]["id"] if len(rows)>200 else None}


def governance(store,db,room,data):
    from .room_services import policy_for
    from .collaboration_store import short
    space=room['space']
    action=data['action']
    if action=='rename_space':
        title=short(data.get('title'),150,'workspace name')
        if not title.isprintable() or not isinstance(data.get('previous'),str):
            raise ValueError('Choose a printable workspace name.')
        if not db.execute('UPDATE spaces SET title=? WHERE id=? AND title=?',
                          (title,space,data['previous'])).rowcount:
            raise ValueError('Workspace changed. Refresh the directory.')
        store.log(db,room['id'],'Owner','renamed workspace to '+title)
        return {'ok':True}
    if action=='directory_role':
        desired=data.get('role')
        if desired not in ('viewer','commenter','editor','admin') or not isinstance(data.get('id'),str):
            raise ValueError('Select a member and role.')
        member=db.execute("""SELECT m.* FROM members m JOIN rooms r ON m.room=r.id
            WHERE m.id=? AND r.space=?""",(data['id'],space)).fetchone()
        if not member or member['role']!=data.get('previous'):
            raise ValueError('Membership changed. Refresh before editing.')
        if db.execute('SELECT 1 FROM provisioned_users WHERE member=?',(member['id'],)).fetchone():
            raise ValueError('Manage provisioned users through the identity provider.')
        if member['partner'] and desired not in ('viewer','commenter'):
            raise ValueError('Partner memberships cannot be elevated.')
        if desired!=member['role']:
            db.execute('UPDATE members SET role=? WHERE id=?',(desired,member['id']))
            store.calls.revoke(member['id'])
            store.log(db,member['room'],'Owner',f"changed {member['name']} from {member['role']} to {desired}")
        return {'ok':True}
    if action=='retention_overview':
        return {'title':db.execute('SELECT title FROM spaces WHERE id=?',(space,)).fetchone()[0],
                'rooms':[dict(r) for r in db.execute("""SELECT r.id,r.title,
                    coalesce(p.days,0) days,coalesce(p.hold,0) hold,
                    (SELECT count(*) FROM messages m WHERE m.room=r.id AND m.body!='') messages,
                    (SELECT count(*) FROM direct_posts d JOIN direct_threads t ON d.thread=t.id WHERE t.room=r.id) direct
                    FROM rooms r LEFT JOIN room_policy p ON r.id=p.room WHERE r.space=? ORDER BY r.title,r.id""",(space,))]}
    changes=data.get('rooms')
    days=data.get('days')
    hold=data.get('hold')
    reason=short(data.get('reason'),200,'policy reason')
    if (type(days) is not int or not 0<=days<=36500 or type(hold) is not bool or
            not isinstance(changes,list) or not 1<=len(changes)<=300 or not reason.isprintable()):
        raise ValueError('Select 1–300 rooms, a retention period and a reason.')
    seen=set()
    for item in changes:
        if not isinstance(item,dict) or not isinstance(item.get('id'),str):
            raise ValueError('Invalid channel.')
        key=item['id']
        if key in seen or not db.execute('SELECT 1 FROM rooms WHERE space=? AND id=?',(space,key)).fetchone():
            raise ValueError('Select distinct rooms within this workspace.')
        seen.add(key)
        current=policy_for(db,key)
        if any(current[k]!=item.get(k) for k in ('days','hold')):
            raise ValueError('Retention changed. Refresh the directory before applying.')
        db.execute("""INSERT INTO room_policy(room,days,hold,announcements,locked,description)
            VALUES (?,?,?,0,0,'') ON CONFLICT(room) DO UPDATE SET days=excluded.days,hold=excluded.hold""",
            (key,days,hold))
        store.log(db,key,'Owner',f"retention {current['days']}d → {days}d, hold {current['hold']} → {int(hold)} · {reason}")
    return {'updated':len(seen)}
