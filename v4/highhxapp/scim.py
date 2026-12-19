"""Room-restricted SCIM Users service. externalId is the immutable OIDC subject."""
import hmac
import json
import os
import re
from urllib.parse import parse_qs,urlsplit

from . import room_admin,room_oidc
from .storage import NOTE_WRITES

SCHEMA=(
    """CREATE TABLE provisioned_users(member TEXT PRIMARY KEY REFERENCES members(id) ON DELETE CASCADE,
       room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,username TEXT NOT NULL COLLATE NOCASE,
       active INTEGER NOT NULL,UNIQUE(room,username))""",
)
USER="urn:ietf:params:scim:schemas:core:2.0:User"
PREFIX="urn:ietf:params:scim:api:messages:2.0:"


class RequestError(Exception):
    def __init__(self,status,detail):
        self.status=status
        self.detail=detail


def resource(row):
    return dict(schemas=[USER],id=row["member"],externalId=row["subject"],userName=row["username"],
                active=bool(row["active"]),displayName=row["name"],meta={"resourceType":"User"})


def authorize(headers):
    key=os.environ.get("HIGHHX_SCIM_TOKEN","")
    room=os.environ.get("HIGHHX_SCIM_ROOM","")
    if not room_oidc.enabled() or not re.fullmatch("[a-f0-9]{32}",room) or len(key)<32:
        raise RequestError(404,"Service disabled")
    if not hmac.compare_digest(headers.get("Authorization","").encode(),("Bearer "+key).encode()):
        raise RequestError(401,"Invalid provisioning token")
    return room


def field(value):
    if not isinstance(value,str) or not value.strip() or not value.isprintable() or len(value)>255:
        raise RequestError(400,"Invalid string")
    return value.strip()


def dispatch(store,room_id,method,path,body):
    url=urlsplit(path)
    match=re.fullmatch(r"/scim/v2/Users(?:/([0-9a-f]{32}))?/?",url.path)
    if not match:
        raise RequestError(404,"Unknown resource")
    key=match[1]
    with NOTE_WRITES,store.db.transaction() as db:
        room=db.execute("SELECT * FROM rooms WHERE id=?",(room_id,)).fetchone()
        if not room:
            raise RequestError(404,"Room unavailable")
        sql="""SELECT s.member,s.username,s.active,m.name,f.subject FROM provisioned_users s
               JOIN members m ON m.id=s.member JOIN federated_members f ON f.member=m.id
               WHERE s.room=? AND m.room=s.room AND f.issuer=?"""
        params=[room_id,room_oidc.issuer()]
        if method=="GET" and not key:
            args=parse_qs(url.query,max_num_fields=10)
            start=max(1,int(args.get("startIndex",["1"])[0]))
            count=min(100,max(0,int(args.get("count",["100"])[0])))
            if "filter" in args:
                condition=re.fullmatch(r'(userName|externalId) +eq +"([^"]+)"',args["filter"][0],re.I)
                if not condition:
                    raise RequestError(400,"Only userName and externalId equality filters are supported")
                sql+=" AND "+("s.username" if condition[1].lower()=="username" else "f.subject")+"=?"
                params.append(condition[2])
            total=db.execute("SELECT count(*) FROM ("+sql+")",params).fetchone()[0]
            rows=[resource(row) for row in db.execute(sql+" ORDER BY s.member LIMIT ? OFFSET ?",[*params,count,start-1])]
            return 200,dict(schemas=[PREFIX+"ListResponse"],totalResults=total,startIndex=start,
                            itemsPerPage=len(rows),Resources=rows)
        current=db.execute(sql+" AND s.member=?",[*params,key]).fetchone() if key else None
        if key and not current:
            raise RequestError(404,"User unavailable")
        if method=="GET":
            return 200,resource(current)
        if method=="DELETE" and key:
            room_admin.revoke(db,store.calls,key)
            store.log(db,room_id,"SCIM","deleted membership "+key)
            return 204,None
        if not isinstance(body,dict):
            raise RequestError(400,"Object required")
        if method=="PATCH" and key:
            changes={}
            operations=body.get("Operations")
            if not isinstance(operations,list) or not 1<=len(operations)<=20:
                raise RequestError(400,"Invalid patch")
            for op in operations:
                if op["op"].lower() not in ("add","replace"):
                    raise RequestError(400,"Unsupported operation")
                fields={op["path"]:op["value"]} if "path" in op else op["value"]
                if not isinstance(fields,dict) or set(fields)-{"userName","displayName","active"}:
                    raise RequestError(400,"Unsupported field")
                changes.update(fields)
            body={**resource(current),**changes}
        elif not (method=="POST" and not key or method=="PUT" and key):
            raise RequestError(405,"Unsupported method")
        username=field(body.get("userName"))
        subject=field(body.get("externalId"))
        display=field(body.get("displayName") or username)
        active=body.get("active",True)
        if type(active) is not bool or len(display)>80:
            raise RequestError(400,"Invalid active flag or display name")
        if db.execute("SELECT 1 FROM provisioned_users WHERE room=? AND username=? AND member!=?",
                      (room_id,username,key or "")).fetchone():
            raise RequestError(409,"Duplicate userName")
        if not key:
            if db.execute("SELECT 1 FROM federated_members WHERE issuer=? AND subject=?",(room_oidc.issuer(),subject)).fetchone():
                raise RequestError(409,"Subject unavailable")
            key=room_oidc.provision(db,room,dict(name=display,subject=subject,role="viewer"))
            db.execute("INSERT INTO provisioned_users VALUES(?,?,?,?)",(key,room_id,username,active))
        else:
            if current["subject"]!=subject:
                raise RequestError(400,"Immutable externalId")
            db.execute("UPDATE provisioned_users SET username=?,active=? WHERE member=?",(username,active,key))
            db.execute("UPDATE members SET name=? WHERE id=?",(display,key))
        if not active:
            store.calls.revoke(key)
            db.execute("DELETE FROM scheduled_posts WHERE author=?",(key,))
            db.execute("DELETE FROM post_receipts WHERE author=?",(key,))
            db.execute("DELETE FROM chat_uploads WHERE author=?",(key,))
            db.execute("DELETE FROM room_devices WHERE member=?",(key,))
        store.log(db,room_id,"SCIM",method+" "+key+(" active" if active else " suspended"))
        return (201 if method=="POST" else 200),resource(db.execute(sql+" AND s.member=?",[*params,key]).fetchone())


def serve(handler):
    try:
        if not handler.host_ok() or not handler.server.allow(handler.client_address[0],"scim"):
            raise RequestError(403,"Request denied")
        room=authorize(handler.headers)
        body=None
        if handler.command in ("POST","PUT","PATCH"):
            size=int(handler.headers.get("Content-Length",0))
            if not 0<size<=65536 or handler.headers.get("Transfer-Encoding"):
                raise RequestError(413,"Invalid request size")
            body=json.loads(handler.rfile.read(size))
        status,result=dispatch(handler.server.access,room,handler.command,handler.path,body)
    except (RequestError,ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as exc:
        status=exc.status if isinstance(exc,RequestError) else 400
        result=dict(schemas=[PREFIX+"Error"],status=str(status),
                    detail=exc.detail if isinstance(exc,RequestError) else "Invalid provisioning request")
    handler.respond(status,json.dumps(result) if result else "","application/scim+json")
