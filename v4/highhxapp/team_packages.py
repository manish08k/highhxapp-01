"""Store opaque signed OpenPGP packages, never Vault keys or plaintext."""
import base64
from time import time

SCHEMA=(
    """CREATE TABLE team_packages(team TEXT REFERENCES teams(id) ON DELETE CASCADE,
       room TEXT REFERENCES rooms(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
       publisher TEXT NOT NULL,updated REAL NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(team,room))""",
)


def action(db,room,actor,data):
    options=db.execute("""SELECT t.id,t.name,coalesce(p.revision,0) AS revision,p.updated FROM teams t
        JOIN team_members m ON m.team=t.id LEFT JOIN team_packages p ON p.team=t.id AND p.room=?
        WHERE m.member=? AND t.space=? ORDER BY t.name""",(room["id"],actor["id"],room["space"]))
    teams={row["id"]:dict(row) for row in options}
    if data["action"]=="package_list":
        return list(teams.values())
    team=data.get("team")
    if not isinstance(team,str) or team not in teams:
        raise ValueError("Team membership required.")
    version=teams[team]["revision"]
    if data["action"]=="package_read":
        row=db.execute("SELECT payload FROM team_packages WHERE team=? AND room=?",
                       (team,room["id"])).fetchone()
        if not row:
            raise ValueError("No snapshot available.")
        return {"revision":version,"payload":base64.b64encode(row[0]).decode("ascii")}
    if actor["role"]!="admin":
        raise ValueError("An administrator in this team must publish the snapshot.")
    if type(data.get("revision")) is not int or version!=data["revision"]:
        raise ValueError("Snapshot changed. Check the latest revision before publishing.")
    encoded=data.get("payload")
    if not isinstance(encoded,str) or len(encoded)>1000000:
        raise ValueError("Snapshot exceeds 750 KB.")
    payload=base64.b64decode(encoded,validate=True)
    if len(payload)<64 or payload[0] not in (0x84,0x85,0x86,0xc1):
        raise ValueError("Expected a binary public-key encrypted OpenPGP message.")
    db.execute("INSERT OR REPLACE INTO team_packages VALUES(?,?,?,?,?,?)",
               (team,room["id"],version+1,actor["id"],time(),payload))
    return {"revision":version+1}


LINK_SCHEMA=("""CREATE TABLE package_links(
    id TEXT PRIMARY KEY,team TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    publisher TEXT NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL,payload BLOB NOT NULL)""",
    "CREATE INDEX package_link_expiry ON package_links(expires)",
    """CREATE TRIGGER package_membership_ended AFTER DELETE ON team_members BEGIN
        DELETE FROM package_links WHERE team=OLD.team AND publisher=OLD.member; END""",
    """CREATE TRIGGER package_admin_ended AFTER UPDATE OF role ON members WHEN NEW.role!='admin' BEGIN
        DELETE FROM package_links WHERE publisher=NEW.id; END""")
LINK_ACTIONS=('package_link_create','package_link_read','package_link_revoke','package_links')


def link_action(db,room,actor,data):
    import re
    op=data['action']
    team=data.get('team')
    if not isinstance(team,str) or not db.execute("""SELECT 1 FROM teams t JOIN team_members m ON t.id=m.team
            WHERE m.member=? AND t.id=? AND t.space=?""",(actor['id'],team,room['space'])).fetchone():
        raise ValueError('Team membership required.')
    now=int(time())
    db.execute('DELETE FROM package_links WHERE expires<=?',(now,))
    scope=(team,room['id'])
    if op=='package_links':
        return [dict(row) for row in db.execute("""SELECT id,expires FROM package_links
              WHERE team=? AND room=? AND publisher=? ORDER BY expires""",(*scope,actor['id']))]
    key=data.get('link')
    if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{32}',key):
        raise ValueError('Invalid transfer reference.')
    if op=='package_link_create':
        expires=data.get('expires')
        if actor['role']!='admin' or type(expires)!=int or not now<expires<=now+604800:
            raise ValueError('A team administrator can issue links for up to seven days.')
        if db.execute('SELECT count(*) FROM package_links WHERE team=? AND room=?',scope).fetchone()[0]>=30:
            raise ValueError('Revoke an existing transfer first.')
        encoded=data.get('payload')
        if not isinstance(encoded,str) or len(encoded)>1000000:
            raise ValueError('Package exceeds 750 KB.')
        payload=base64.b64decode(encoded,validate=True)
        if len(payload)<64 or payload[0] not in (0x84,0x85,0x86,0xc1):
            raise ValueError('Expected encrypted OpenPGP data.')
        if not db.execute('INSERT OR IGNORE INTO package_links VALUES(?,?,?,?,?,?)',
                          (key,*scope,actor['id'],expires,payload)).rowcount:
            raise ValueError('Transfer identifier in use.')
        return {'expires':expires}
    if op=='package_link_revoke':
        if not db.execute('DELETE FROM package_links WHERE team=? AND room=? AND id=? AND publisher=?',
                          (*scope,key,actor['id'])).rowcount:
            raise ValueError('Transfer unavailable.')
        return {'revoked':True}
    row=db.execute('SELECT expires,payload FROM package_links WHERE team=? AND room=? AND id=?',
                   (*scope,key)).fetchone()
    if not row:
        raise ValueError('Transfer unavailable.')
    return {'expires':row[0],'payload':base64.b64encode(row[1]).decode('ascii')}
