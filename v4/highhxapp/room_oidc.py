"""OIDC authorization code + PKCE for explicitly provisioned room guests."""
import importlib.util
import os
import secrets
from threading import Lock
from time import monotonic,time
from urllib.parse import urlsplit
from uuid import uuid4

from .room_identity import issue

SCHEMA=(
    """CREATE TABLE federated_members(issuer TEXT NOT NULL,subject TEXT NOT NULL,
       member TEXT UNIQUE NOT NULL REFERENCES members(id) ON DELETE CASCADE,
       PRIMARY KEY(issuer,subject))""",
)


def issuer():
    return os.getenv("HIGHHX_OIDC_ISSUER","")


def enabled():
    return bool(issuer() and os.getenv("HIGHHX_OIDC_CLIENT_ID") and os.getenv("HIGHHX_OIDC_CLIENT_SECRET")
                and importlib.util.find_spec("authlib") and importlib.util.find_spec("requests"))


def provision(db,room,data):
    from .room_admin import access
    name,subject,role=data.get("name"),data.get("subject"),data.get("role")
    if (not enabled() or not isinstance(name,str) or not name.strip() or not name.isprintable()
            or len(name)>80 or not isinstance(subject,str) or not 1<=len(subject)<=255
            or not subject.isascii() or not subject.isprintable() or role not in ("viewer","commenter","editor")):
        raise ValueError("Check provider configuration, display name, subject and role.")
    policy=access(db,room["space"])
    if db.execute("SELECT count(*) FROM members m JOIN rooms r ON r.id=m.room WHERE r.space=?",
                  (room["space"],)).fetchone()[0]>=policy["member_limit"]:
        raise ValueError("Workspace member limit reached.")
    if db.execute("SELECT 1 FROM federated_members WHERE issuer=? AND subject=?",(issuer(),subject)).fetchone():
        raise ValueError("Subject already provisioned. Revoke the earlier binding first.")
    user=uuid4().hex
    db.execute("INSERT INTO members(id,room,name,role,token,joined) VALUES(?,?,?,?,?,?)",
               (user,room["id"],name.strip(),role,secrets.token_hex(32),time()))
    db.execute("INSERT INTO federated_members VALUES(?,?,?)",(issuer(),subject,user))
    return user


def complete(db,subject):
    row=db.execute("SELECT member FROM federated_members WHERE issuer=? AND subject=? AND member NOT IN (SELECT member FROM provisioned_users WHERE active=0)",(issuer(),subject)).fetchone()
    if not row:
        raise ValueError("No active room membership for this account.")
    return issue(db,row[0],"OIDC")


def https(url):
    parts=urlsplit(url)
    if parts.scheme!="https" or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ValueError()
    return url


def metadata():
    import requests
    url=https(issuer()).rstrip("/")+"/.well-known/openid-configuration"
    result=requests.get(url,timeout=4,allow_redirects=False)
    if result.status_code!=200:
        raise ValueError()
    info=result.json()
    if info.get("issuer")!=issuer():
        raise ValueError()
    for key in ("authorization_endpoint","token_endpoint","jwks_uri"):
        https(info[key])
    return info


def verify(token,keys,nonce,client_id):
    from authlib.oidc.core import CodeIDToken
    from joserfc import jwt
    from joserfc.jwk import KeySet
    parsed=jwt.decode(token["id_token"],KeySet.import_key_set(keys),algorithms=["RS256","ES256"])
    claims=CodeIDToken(parsed.claims,parsed.header,{"iss":{"value":issuer()}},
                       {"client_id":client_id,"nonce":nonce,"access_token":token["access_token"]})
    claims.validate(leeway=30)
    if (claims.get("iss")!=issuer() or claims.get("nonce")!=nonce or
            client_id not in ([claims["aud"]] if isinstance(claims["aud"],str) else claims["aud"])):
        raise ValueError()
    return claims["sub"]


class Login:
    def __init__(self):
        self.pending={}
        self.lock=Lock()

    def exchange(self,origin,data):
        if not enabled():
            raise ValueError("OIDC is unavailable.")
        try:
            import requests
            from authlib.integrations.requests_client import OAuth2Session
            client_id=os.environ["HIGHHX_OIDC_CLIENT_ID"]
            redirect=https(origin)+"/"
            with OAuth2Session(client_id,os.environ["HIGHHX_OIDC_CLIENT_SECRET"],scope="openid",
                               redirect_uri=redirect,code_challenge_method="S256") as client:
                if data["action"]=="oidc_begin":
                    info=metadata()
                    verifier=secrets.token_urlsafe(48)
                    nonce=secrets.token_urlsafe(32)
                    binding=secrets.token_urlsafe(32)
                    url,state=client.create_authorization_url(info["authorization_endpoint"],
                                                               nonce=nonce,code_verifier=verifier)
                    with self.lock:
                        now=monotonic()
                        self.pending={k:v for k,v in self.pending.items() if v[0]>now}
                        if len(self.pending)>=250:
                            raise ValueError()
                        self.pending[state]=(now+300,binding,origin,nonce,verifier,info)
                    return dict(url=url,state=state,binding=binding)
                with self.lock:
                    expiry,binding,host,nonce,verifier,info=self.pending.pop(data["state"])
                if (monotonic()>expiry or host!=origin or not secrets.compare_digest(binding,data["binding"])
                        or not isinstance(data.get("code"),str) or not 1<=len(data["code"])<=8192):
                    raise ValueError()
                token=client.fetch_token(info["token_endpoint"],grant_type="authorization_code",code=data["code"],
                                         code_verifier=verifier,timeout=5,allow_redirects=False)
                response=requests.get(info["jwks_uri"],timeout=4,allow_redirects=False)
                if response.status_code!=200:
                    raise ValueError()
                return verify(token,response.json(),nonce,client_id)
        except Exception:
            raise ValueError("Identity provider sign-in failed. Start again.") from None
