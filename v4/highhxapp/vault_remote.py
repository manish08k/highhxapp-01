"""Explicit HTTPS transport for opaque team packages. Redirects are not followed."""
from http.client import HTTPSConnection
import json
import ssl
from urllib.parse import urlsplit


def request(origin,fields,token=None):
    url=urlsplit(origin)
    if (url.scheme!="https" or not url.hostname or url.username is not None or url.password is not None
            or url.path not in ("","/") or url.query or url.fragment):
        raise ValueError()
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    client=HTTPSConnection(url.hostname,url.port or 443,timeout=12,context=context)
    headers={"Content-Type":"application/json","Origin":"https://"+url.netloc,"X-HIGHHX-Room":"1"}
    if token:
        headers["Authorization"]="Bearer "+token
    try:
        client.request("POST","/room",body=json.dumps(fields).encode(),headers=headers)
        response=client.getresponse()
        if response.status!=200:
            raise SystemExit("Room request rejected. Check membership, session expiry and revision.")
        body=response.read(1100001)
        if len(body)>1100000:
            raise ValueError()
        return json.loads(body)
    finally:
        client.close()
