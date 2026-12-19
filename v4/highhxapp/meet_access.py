"""Call admission and short-lived Coturn REST credentials."""
import base64
import hmac
import os
import re
from time import monotonic, time
from uuid import uuid4

SCHEMA=("ALTER TABLE room_policy ADD COLUMN waiting INTEGER NOT NULL DEFAULT 0",)


def ice_config():
    servers=[]
    turn=False
    for raw in os.getenv("HIGHHX_ICE_URLS","").split(","):
        url=raw.strip()
        if not url:
            continue
        match=re.fullmatch(r"(stun|turn|turns):([a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::([0-9]{1,5}))?(?:\?transport=(tcp|udp))?",url)
        if not match or not 1<=int(match[3] or 3478)<=65535 or len(servers)>=8:
            raise ValueError("Invalid ICE server configuration.")
        entry={"urls":url}
        if match[1]!="stun":
            secret=os.getenv("HIGHHX_TURN_SECRET","")
            if len(secret)<32:
                raise ValueError("TURN requires a configured shared secret.")
            turn=True
            user=f"{int(time())+3600}:{uuid4().hex}"
            entry.update(username=user,credential=base64.b64encode(
                hmac.digest(secret.encode(),user.encode(),"sha1")).decode())
        servers.append(entry)
    relay=os.getenv("HIGHHX_RELAY_ONLY","0")
    if relay not in ("0","1") or relay=="1" and not turn:
        raise ValueError("Relay-only calls require TURN.")
    return {"iceServers":servers,"iceTransportPolicy":"relay" if relay=="1" else "all"}


class Lobby:
    def __init__(self):
        self.entries={}

    def purge(self):
        now=monotonic()
        for key,entry in list(self.entries.items()):
            if entry["until"]<now:
                del self.entries[key]

    def revoke(self,user):
        for key in list(self.entries):
            if self.entries[key]["actor"]==user:
                del self.entries[key]

    def action(self,room,actor,data,required):
        self.purge()
        owner=actor["role"]=="owner"
        action=data["action"]
        host=owner or actor.get("cohost",False)
        if host and action=="lobby":
            return [dict(peer=k[1],name=v["name"],member=v["actor"])
                    for k,v in self.entries.items() if k[0]==room and v["state"]=="waiting" and v["actor"]!=actor["id"]]
        peer=data.get("peer")
        if not isinstance(peer,str) or not 1<=len(peer)<=64 or peer.strip()!=peer:
            raise ValueError("Invalid device.")
        key=(room,peer)
        entry=self.entries.get(key)
        if action=="admission":
            if not host or not entry or entry["actor"]==actor["id"] or entry["state"]!="waiting" or type(data.get("allow")) is not bool:
                raise ValueError("Admission unavailable.")
            entry["state"]="allowed" if data["allow"] else "denied"
            entry["until"]=monotonic()+60
            return {"ok":True}
        if entry and entry["actor"]!=actor["id"]:
            raise ValueError("Device unavailable.")
        if action=="call_leave":
            self.entries.pop(key,None)
            return
        if owner or not required:
            return {"state":"allowed"}
        if action=="knock" and not entry:
            if len(self.entries)>=1000 or sum(v["actor"]==actor["id"] for v in self.entries.values())>=3:
                raise ValueError("Waiting room full.")
            entry=self.entries[key]=dict(actor=actor["id"],name=actor["name"],state="waiting")
        if action=="knock":
            if entry["state"]=="waiting":
                entry["until"]=monotonic()+20
            return {"state":entry["state"]}
        if not entry or entry["state"]!="allowed":
            raise ValueError("Owner approval required.")
        del self.entries[key]
