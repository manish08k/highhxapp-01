"""Single-redemption invitation aliases and optional per-invitation passwords."""
import base64
import hashlib
import hmac
import secrets

SCHEMA=(
    """CREATE TABLE meeting_codes(invitation TEXT PRIMARY KEY REFERENCES invitations(key)
       ON DELETE CASCADE,alias TEXT NOT NULL UNIQUE,salt BLOB,verifier BLOB)""",
)


def derive(password,salt):
    if not isinstance(password,str) or not 10<=len(password)<=128 or not password.strip():
        raise ValueError("Choose a meeting password of 10 to 128 characters.")
    return hashlib.scrypt(password.encode(),salt=salt,n=32768,r=8,p=2,maxmem=64*1024*1024)


def issue(db,key,password):
    alias=base64.b32encode(secrets.token_bytes(10)).decode()
    salt=secrets.token_bytes(16) if password!="" else None
    verifier=derive(password,salt) if salt else None
    db.execute("INSERT INTO meeting_codes VALUES(?,?,?,?)",
               (key,hashlib.sha256(alias.encode()).hexdigest(),salt,verifier))
    return "-".join(alias[i:i+4] for i in range(0,16,4))


def resolve(db,code,password):
    alias=code.replace("-","").upper()
    if len(alias)==16:
        row=db.execute("SELECT invitation FROM meeting_codes WHERE alias=?",
                       (hashlib.sha256(alias.encode()).hexdigest(),)).fetchone()
        if not row:
            raise ValueError("Invalid or expired meeting code.")
        key=row[0]
    else:
        key=hashlib.sha256(code.encode()).hexdigest()
    row=db.execute("SELECT salt,verifier FROM meeting_codes WHERE invitation=?",(key,)).fetchone()
    if row and row[0]:
        if not password or not hmac.compare_digest(derive(password,row[0]),row[1]):
            raise ValueError("A valid meeting password is required.")
    return key
