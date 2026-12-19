"""Guest passkeys for existing memberships. No access to workspace owner sessions."""
import base64
import hashlib
import importlib.util
import json
import secrets
import sqlite3
from threading import Lock
from time import monotonic, time
from urllib.parse import urlsplit

SCHEMA=(
    """CREATE TABLE room_passkeys(credential BLOB PRIMARY KEY,member TEXT NOT NULL REFERENCES members(id)
       ON DELETE CASCADE,public_key BLOB NOT NULL,counter INTEGER NOT NULL,created REAL NOT NULL)""",
    """CREATE TABLE room_devices(token TEXT PRIMARY KEY,member TEXT NOT NULL REFERENCES members(id)
       ON DELETE CASCADE,expires REAL NOT NULL)""",
    "CREATE INDEX room_devices_member ON room_devices(member,expires)",
)


DEVICE_ADMIN=(
    "ALTER TABLE room_devices ADD COLUMN public_id TEXT",
    "ALTER TABLE room_devices ADD COLUMN issued REAL",
    "ALTER TABLE room_devices ADD COLUMN method TEXT NOT NULL DEFAULT 'Existing session'",
    "UPDATE room_devices SET public_id=lower(hex(randomblob(16)))",
    "CREATE UNIQUE INDEX device_ids ON room_devices(public_id)",
)


def issue(db,member,method):
    now=time()
    row=db.execute("SELECT * FROM members WHERE id=? AND (expires IS NULL OR expires>?)",(member,now)).fetchone()
    if not row:
        raise ValueError("Access expired or revoked.")
    db.execute("DELETE FROM room_devices WHERE expires<=?",(now,))
    db.execute("""DELETE FROM room_devices WHERE token IN (SELECT token FROM room_devices
        WHERE member=? ORDER BY expires DESC LIMIT -1 OFFSET 9)""",(member,))
    token=secrets.token_urlsafe(32)
    expiry=min(now+43200,row["expires"] or now+43200)
    public_id=secrets.token_hex(16)
    db.execute("""INSERT INTO room_devices(token,member,expires,public_id,issued,method)
                VALUES (?,?,?,?,?,?)""",(hashlib.sha256(token.encode()).hexdigest(),member,expiry,public_id,now,method))
    db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
               (row["room"],row["name"],method+" sign-in",now))
    return dict(user=member,name=row["name"],room=row["room"],role=row["role"],token=token,authMethod=method,device=public_id)


class Passkeys:
    def __init__(self):
        self.pending={}
        self.lock=Lock()

    def handle(self,db,origin,data,actor=None):
        if not origin.startswith("https://") or not importlib.util.find_spec("webauthn"):
            raise ValueError("Passkeys require the HTTPS service and identity extra.")
        import webauthn as web
        from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, ResidentKeyRequirement,
                                             UserVerificationRequirement)
        action=data["action"]
        register=action.startswith("register_")
        user=actor["id"] if register else None
        rp=urlsplit(origin).hostname
        if register:
            row=db.execute("SELECT joined FROM members WHERE id=?",(user,)).fetchone()
            if (not row or not row["joined"] or time()-row["joined"]>300 or
                    db.execute("SELECT 1 FROM room_passkeys WHERE member=?",(user,)).fetchone()):
                raise ValueError("Register one passkey within five minutes of accepting a fresh invitation.")
        if action.endswith("_begin"):
            if register:
                selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED,
                    require_resident_key=True,user_verification=UserVerificationRequirement.REQUIRED)
                options=web.generate_registration_options(rp_id=rp,rp_name="HIGHHX Connect",
                    user_id=user.encode(),user_name=actor["name"]+" · "+user[:8],authenticator_selection=selection)
            else:
                options=web.generate_authentication_options(rp_id=rp,user_verification=UserVerificationRequirement.REQUIRED)
            handle=secrets.token_urlsafe(24)
            with self.lock:
                now=monotonic()
                self.pending={k:v for k,v in self.pending.items() if v[0]>now}
                if len(self.pending)>=500:
                    raise ValueError("Too many pending sign-ins.")
                self.pending[handle]=(now+90,origin,user,options.challenge)
            return {"handle":handle,"options":json.loads(web.options_to_json(options))}
        with self.lock:
            pending=self.pending.pop(data.get("handle"),None)
        if not pending or pending[0]<monotonic() or pending[1:3]!=(origin,user):
            raise ValueError("Request a fresh passkey challenge.")
        credential=data.get("credential")
        kwargs=dict(credential=credential,expected_challenge=pending[3],expected_rp_id=rp,
                    expected_origin=origin,require_user_verification=True)
        try:
            if register:
                verified=web.verify_registration_response(**kwargs)
                db.execute("INSERT INTO room_passkeys VALUES(?,?,?,?,?)",
                           (verified.credential_id,user,verified.credential_public_key,verified.sign_count,time()))
                db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
                           (data["room"],actor["name"],"registered passkey",time()))
                return {"ok":True}
            raw=base64.urlsafe_b64decode(credential["rawId"]+"===")
            entry=db.execute("SELECT * FROM room_passkeys WHERE credential=?",(raw,)).fetchone()
            if not entry or base64.urlsafe_b64decode(credential["response"]["userHandle"]+"===")!=entry["member"].encode():
                raise ValueError()
            result=web.verify_authentication_response(**kwargs,credential_public_key=entry["public_key"],
                                                     credential_current_sign_count=entry["counter"])
            if result.credential_id!=raw:
                raise ValueError()
            db.execute("UPDATE room_passkeys SET counter=? WHERE credential=?",(result.new_sign_count,raw))
            return issue(db,entry["member"],"Passkey")
        except sqlite3.OperationalError:
            raise
        except Exception:
            raise ValueError("Passkey verification failed.") from None
