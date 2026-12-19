"""Optional owner approval gate for team ciphertext delivery. No Vault keys."""
import hashlib
import secrets
from time import time

SCHEMA=(
    "ALTER TABLE rooms ADD COLUMN package_gate INTEGER NOT NULL DEFAULT 0",
    """CREATE TABLE package_devices(
        id TEXT PRIMARY KEY,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        member TEXT NOT NULL REFERENCES members(id) ON DELETE CASCADE,
        digest TEXT NOT NULL UNIQUE,label TEXT NOT NULL,approved INTEGER NOT NULL,
        expires INTEGER NOT NULL)""",
    "CREATE INDEX package_device_owner ON package_devices(room,member)",
    "CREATE INDEX package_device_expiry ON package_devices(expires)",
)
PASSKEY_SCHEMA=("ALTER TABLE rooms ADD COLUMN package_passkey INTEGER NOT NULL DEFAULT 0",)
ADMIN=('package_passkey','package_devices','package_gate','package_approve','package_revoke')


def manage(store,db,room,actor,data):
    op=data['action']
    key=room['id']
    now=int(time())
    db.execute('DELETE FROM package_devices WHERE expires<=?',(now,))
    if op=='package_register':
        label=data.get('label')
        if not isinstance(label,str) or not label.strip() or not label.isprintable() or len(label)>60:
            raise ValueError('Provide a device name of up to 60 characters.')
        if db.execute('SELECT count(*) FROM package_devices WHERE room=? AND member=?',
                      (key,actor['id'])).fetchone()[0]>=10:
            raise ValueError('Device limit reached. Contact the workspace owner.')
        device=secrets.token_hex(16)
        token=secrets.token_urlsafe(32)
        db.execute('INSERT INTO package_devices VALUES(?,?,?,?,?,0,?)',
                   (device,key,actor['id'],hashlib.sha256(token.encode()).hexdigest(),label.strip(),now+900))
        store.log(db,key,actor['name'],'requested Vault package access '+device)
        return {'id':device,'credential':token}
    if actor['role']!='owner':
        raise ValueError('Workspace owner required.')
    if op=='package_devices':
        rows=db.execute("""SELECT d.id,d.label,d.approved,d.expires,m.id member,m.name
            FROM package_devices d JOIN members m ON m.id=d.member WHERE d.room=?
            ORDER BY d.approved,d.expires""",(key,))
        return {'required':bool(room['package_gate']),'passkey':bool(room['package_passkey']),'devices':[dict(row) for row in rows]}
    if op=='package_passkey':
        enabled=data.get('enabled')
        if type(enabled) is not bool or data.get('previous') is not bool(room['package_passkey']):
            raise ValueError('Reload passkey policy.')
        db.execute('UPDATE rooms SET package_passkey=? WHERE id=?',(enabled,key))
        store.log(db,key,'Owner','Vault passkey '+('required' if enabled else 'optional'))
        return {'ok':True}
    if op=='package_gate':
        enabled=data.get('enabled')
        if type(enabled) is not bool or data.get('previous') is not bool(room['package_gate']):
            raise ValueError('Reload device policy.')
        db.execute('UPDATE rooms SET package_gate=? WHERE id=?',(enabled,key))
        store.log(db,key,'Owner','Vault device approval '+('required' if enabled else 'optional'))
        return {'ok':True}
    device=data.get('id')
    if not isinstance(device,str):
        raise ValueError('Select a device.')
    if op=='package_approve':
        result=db.execute('UPDATE package_devices SET approved=1,expires=? WHERE room=? AND id=? AND approved=0',
                          (now+30*86400,key,device))
    elif op=='package_revoke':
        result=db.execute('DELETE FROM package_devices WHERE room=? AND id=?',(key,device))
    else:
        raise ValueError('Invalid device operation.')
    if not result.rowcount:
        raise ValueError('Device request expired or changed.')
    store.log(db,key,'Owner',op+' '+device)
    return {'ok':True}


def check(db,room,actor,data):
    token=data.get('deviceCredential')
    if not room['package_gate'] and token is None:
        return
    if not isinstance(token,str) or len(token)!=43 or not db.execute(
            """SELECT 1 FROM package_devices WHERE digest=? AND room=? AND member=?
               AND approved=1 AND expires>?""",
            (hashlib.sha256(token.encode()).hexdigest(),room['id'],actor['id'],int(time()))).fetchone():
        raise ValueError('Vault device approval required.')
