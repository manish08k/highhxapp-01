"""Consent is valid only for one live direct-call roster. Never restore it."""
from time import monotonic, time
from . import speaker_activity
from uuid import uuid4


def status(peers,peer):
    request=peers[peer].get("request")
    if not request:
        return None
    roster={key:value["generation"] for key,value in peers.items()}
    if (request["roster"]!=roster or any(monotonic()-p["seen"]>5 for p in peers.values())
            or (not request["active"] and monotonic()>request["deadline"])):
        for p in peers.values():
            p.pop("request",None)
        return None
    slots=list(request["roster"]) if request["speakers"] and request["active"] and request["host"]==peer else []
    return dict(id=request["id"],slots=slots,speakers=request["speakers"],mode=request["mode"],by=request["by"],
                mine=request["host"]==peer,approved=peer in request["yes"],
                count=len(request["yes"]),total=len(peers),active=request["active"])


def decide(db,calls,room,channel,actor,data):
    peers=calls.rooms.get(channel,{})
    key=data.get("peer")
    peer=peers.get(key) if isinstance(key,str) else None
    if not peer or peer["user"]!=actor["id"] or peer["device"]!=actor["device"]:
        raise ValueError("Join the call on this device first.")
    current=status(peers,key)
    choice=data.get("decision")
    if choice=="request":
        if actor["role"] not in ("owner","admin") or current or data.get("mode") not in ("audio","video"):
            raise ValueError("Only a host can request one recording at a time.")
        if any(monotonic()-p["seen"]>5 for p in peers.values()):
            raise ValueError("Wait for the participant list to settle.")
        speakers=data.get("speakers",False)
        if type(speakers) is not bool:
            raise ValueError("Invalid speaker preference.")
        req=dict(speakers=speakers,id=uuid4().hex,host=key,by=actor["name"],mode=data["mode"],yes={key},
                 active=len(peers)==1,deadline=monotonic()+90,
                 roster={k:p["generation"] for k,p in peers.items()})
        for p in peers.values():
            p["request"]=req
    else:
        if not current or data.get("id")!=current["id"]:
            raise ValueError("Recording request expired.")
        req=peer["request"]
        if choice=="approve":
            if key in req["yes"]:
                raise ValueError("Already approved this recording.")
            if req["speakers"] and data.get("speakers") is not True:
                raise ValueError("Speaker attribution requires explicit consent.")
            req["yes"].add(key)
            req["active"]=len(req["yes"])==len(peers)
        elif choice=="stop":
            for p in peers.values():
                p.pop("request",None)
        else:
            raise ValueError("Invalid recording response.")
    try:
        if req["speakers"] and req["active"] and choice!="stop":
            speaker_activity.authorize(db,room,req,peers)
        detail=" with speaker labels" if req["speakers"] else ""
        db.execute("INSERT INTO activity(room,actor,action,time) VALUES(?,?,?,?)",
                   (room,actor["name"],f"recording {req['mode']} {choice} {req['id']}{detail}",time()))
    except Exception:
        for participant in peers.values():
            participant.pop("request",None)
        raise
    return status(peers,key)


POLICY=("ALTER TABLE room_policy ADD COLUMN record_mode TEXT NOT NULL DEFAULT 'hosts' CHECK(record_mode IN ('off','owner','hosts'))",)


def permitted(actor,policy):
    mode=policy["record_mode"]
    return (actor["role"]=="owner" and mode!="off") or (actor["role"]=="admin" and mode=="hosts")


def cancel_room(calls,room):
    for channel,peers in calls.rooms.items():
        if channel==room or channel.startswith(room+"-"):
            for peer in peers.values():
                peer.pop("request",None)
