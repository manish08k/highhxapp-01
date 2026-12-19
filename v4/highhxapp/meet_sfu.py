"""Optional LiveKit deployment. Signing credentials stay in the owner service."""
from datetime import timedelta
import os
import re
from uuid import uuid4

SCHEMA=("ALTER TABLE room_policy ADD COLUMN webinar INTEGER NOT NULL DEFAULT 0",)


SCREEN_POLICY=("ALTER TABLE room_policy ADD COLUMN restrict_share INTEGER NOT NULL DEFAULT 0",)


def can_share(actor,policy):
    return not policy["restrict_share"] or actor["role"] in ("owner","admin")


def endpoint():
    value=os.getenv("HIGHHX_LIVEKIT_URL","")
    if value and not re.fullmatch(r"wss://[A-Za-z0-9.-]+(?::[0-9]{1,5})?",value):
        raise ValueError("Configure a secure LiveKit WebSocket origin.")
    return value


def connect_sources():
    try:
        url=endpoint()
    except ValueError:
        return ""
    return (" "+url+" "+url.replace("wss:","https:")) if url else ""


def ticket(room,actor,policy):
    url=endpoint()
    key=os.getenv("HIGHHX_LIVEKIT_KEY","")
    secret=os.getenv("HIGHHX_LIVEKIT_SECRET","")
    if not url or not key or len(secret)<32:
        raise ValueError("LiveKit service credentials are incomplete.")
    try:
        from livekit import api
    except ImportError as exc:
        raise ValueError("Install the conferencing extra to enable LiveKit.") from exc
    publish=actor["role"] in ("owner","admin") or (not policy["webinar"] and actor["role"]!="viewer")
    identity=actor["id"]+"-"+uuid4().hex
    share=publish and can_share(actor,policy)
    grants=api.VideoGrants(room_join=True,room="highhx-"+room,
                           can_publish_sources=["camera","microphone"] if publish and not share else None,
                           can_publish=publish,can_subscribe=True,can_publish_data=False)
    token=(api.AccessToken(key,secret).with_identity(identity).with_name(actor["name"])
           .with_ttl(timedelta(minutes=2)).with_grants(grants).to_jwt())
    return {"url":url,"token":token,"publish":publish,"share":share,"identity":identity}


# Keep this table independent of membership cascades so a deleted account can
# still be disconnected after an outage. No bearer or API credential is stored.
DISCONNECTS=(
    """CREATE TABLE sfu_grants(identity TEXT PRIMARY KEY,member TEXT NOT NULL,
       room TEXT NOT NULL,origin TEXT NOT NULL,until REAL NOT NULL,
       revoked INTEGER NOT NULL DEFAULT 0,due REAL NOT NULL,attempts INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX sfu_pending ON sfu_grants(revoked,due)",
    "CREATE INDEX sfu_member ON sfu_grants(member)",
    """CREATE TRIGGER sfu_member_deleted BEFORE DELETE ON members BEGIN
       UPDATE sfu_grants SET revoked=1,due=0 WHERE member=OLD.id; END""",
    """CREATE TRIGGER sfu_role_changed AFTER UPDATE OF role ON members WHEN OLD.role!=NEW.role BEGIN
       UPDATE sfu_grants SET revoked=1,due=0 WHERE member=OLD.id; END""",
    """CREATE TRIGGER sfu_suspended AFTER UPDATE OF active ON provisioned_users WHEN NEW.active=0 BEGIN
       UPDATE sfu_grants SET revoked=1,due=0 WHERE member=NEW.member; END""",
)


DEVICE_SCOPE=(
    "ALTER TABLE sfu_grants ADD COLUMN device TEXT",
    """CREATE TRIGGER sfu_logout BEFORE DELETE ON room_devices BEGIN
       UPDATE sfu_grants SET revoked=1,due=0 WHERE device=OLD.token; END""",
)


def remember(db,room,actor,ticket,now,device,channel):
    db.execute("INSERT INTO sfu_tickets VALUES(?,?,?,?,?,?)",
               (ticket["identity"],room,ticket["url"],actor["name"],now,channel))
    db.execute("INSERT INTO sfu_grants(identity,member,room,origin,until,due,device,channel) VALUES(?,?,?,?,?,?,?,?)",
               (ticket["identity"],actor["id"],room,ticket["url"],now+180,now+180,device,channel))


async def reconcile(origin,rows):
    import asyncio
    import aiohttp
    from livekit import api
    key=os.environ["HIGHHX_LIVEKIT_KEY"]
    secret=os.environ["HIGHHX_LIVEKIT_SECRET"]
    async with api.LiveKitAPI(origin,key,secret,timeout=aiohttp.ClientTimeout(total=5)) as client:
        async def check(row):
            participant=api.RoomParticipantIdentity(room="highhx-"+row["channel"],identity=row["identity"])
            try:
                if row["revoked"]:
                    await client.room.remove_participant(participant)
                    return True
                await client.room.get_participant(participant)
                return False
            except api.TwirpError as error:
                if error.code==api.TwirpErrorCode.NOT_FOUND:
                    return True
                raise
        return await asyncio.gather(*(check(row) for row in rows),return_exceptions=True)


def drain(database,now):
    import asyncio
    origin=endpoint()
    if not origin:
        return
    with database.transaction() as db:
        rows=db.execute("""SELECT * FROM sfu_grants WHERE origin=? AND due<=?
            ORDER BY revoked DESC,due LIMIT 32""",(origin,now)).fetchall()
    if not rows:
        return
    try:
        outcomes=asyncio.run(reconcile(origin,rows))
    except (ImportError,KeyError,ValueError,RuntimeError,OSError):
        raise ValueError("SFU administration unavailable.") from None
    failed=False
    with database.transaction() as db:
        for row,result in zip(rows,outcomes):
            key=(row["identity"],row["revoked"])
            if result is True and now>=row["until"]:
                db.execute("DELETE FROM sfu_grants WHERE identity=? AND revoked=?",key)
                continue
            attempts=0
            delay=10 if row["revoked"] else 300
            if isinstance(result,BaseException):
                failed=True
                attempts=min(row["attempts"]+1,5)
                delay=5*2**attempts
            db.execute("UPDATE sfu_grants SET due=?,attempts=? WHERE identity=? AND revoked=?",
                       (now+delay,attempts,*key))
    if failed:
        raise ValueError("SFU administration will retry.")


ATTENDANCE=(
    """CREATE TABLE sfu_tickets(identity TEXT PRIMARY KEY,room TEXT REFERENCES rooms(id)
       ON DELETE CASCADE,origin TEXT NOT NULL,name TEXT NOT NULL,issued REAL NOT NULL)""",
    """CREATE TABLE sfu_visits(sid TEXT PRIMARY KEY,identity TEXT NOT NULL,
       room TEXT REFERENCES rooms(id) ON DELETE CASCADE,name TEXT NOT NULL,joined INTEGER,departed INTEGER)""",
    "CREATE INDEX sfu_visits_room ON sfu_visits(room,joined)",
    "CREATE TABLE sfu_events(event_id TEXT PRIMARY KEY,received REAL NOT NULL)",
)


def webhook(database,raw,authorization,now):
    origin=endpoint()
    if not origin or not authorization or len(authorization)>8192:
        raise ValueError("Webhook disabled or unsigned.")
    try:
        from livekit import api
        verifier=api.TokenVerifier(os.environ["HIGHHX_LIVEKIT_KEY"],os.environ["HIGHHX_LIVEKIT_SECRET"])
        event=api.WebhookReceiver(verifier).receive(raw.decode("utf-8"),authorization)
    except Exception:
        # The SDK raises plain Exception for a missing or mismatched body hash.
        raise ValueError("Invalid webhook signature or body.") from None
    if event.event not in ("participant_joined","participant_left"):
        return
    sid=event.participant.sid
    identity=event.participant.identity
    when=event.created_at
    if not (0<len(sid)<=128 and 0<len(event.id)<=128 and now-86400<=when<=now+60):
        raise ValueError("Invalid event metadata.")
    with database.transaction() as db:
        ticket_row=db.execute("SELECT * FROM sfu_tickets WHERE identity=? AND origin=?",
                              (identity,origin)).fetchone()
        if not ticket_row or event.room.name!="highhx-"+ticket_row["channel"] or when<ticket_row["issued"]-60:
            return
        if not db.execute("INSERT OR IGNORE INTO sfu_events VALUES(?,?)",(event.id,now)).rowcount:
            return
        room=ticket_row["room"]
        db.execute("INSERT OR IGNORE INTO sfu_visits(sid,identity,room,name) VALUES(?,?,?,?)",
                   (sid,identity,room,ticket_row["name"]))
        if event.event=="participant_joined":
            db.execute("""UPDATE sfu_visits SET joined=? WHERE sid=? AND identity=? AND room=?
                       AND joined IS NULL AND (departed IS NULL OR departed>=?)""",(when,sid,identity,room,when))
        else:
            db.execute("""UPDATE sfu_visits SET departed=? WHERE sid=? AND identity=? AND room=?
                       AND departed IS NULL AND (joined IS NULL OR joined<=?)""",(when,sid,identity,room,when))
