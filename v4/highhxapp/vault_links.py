"""Isolated client for team-bound OpenPGP transfers."""
import base64
import re
import secrets
from time import time

from . import vault_exchange as exchange
from .vault_remote import request


def send(remote,op,team,**args):
    if not re.fullmatch('[a-f0-9]{32}',team):
        raise ValueError()
    if remote.get('deviceCredential'):
        args['deviceCredential']=remote['deviceCredential']
    return request(remote['origin'],dict(action='package_'+op,room=remote['room'],team=team,**args),remote['token'])


def reference(team,key):
    return f'hhvault-share://{team}/{key}'


def parse(value):
    match=re.fullmatch('hhvault-share://([0-9a-f]{32})/([0-9a-f]{32})',value)
    if not match:
        raise ValueError()
    return match.groups()


def scope(remote,team,key,expires):
    return ['expiring-v1',remote['origin'],remote['room'],team,key,expires]


def publish(remote,team,record,signer,recipient,minutes):
    if type(minutes)!=int or not 1<=minutes<=10080:
        raise ValueError()
    key=secrets.token_hex(16)
    expires=int(time())+60*minutes
    payload=exchange.pack([record],signer,[recipient],scope=scope(remote,team,key,expires))
    if len(payload)>750000:
        raise ValueError()
    result=send(remote,'link_create',team,link=key,expires=expires,payload=base64.b64encode(payload).decode())
    if result.get('expires')!=expires:
        raise ValueError()
    return reference(team,key)


def receive(remote,uri,signer):
    team,key=parse(uri)
    result=send(remote,'link_read',team,link=key)
    expires=result['expires']
    if type(expires)!=int or not time()<expires<=time()+604800:
        raise ValueError()
    records=exchange.unpack(base64.b64decode(result['payload'],validate=True),signer,
                            scope=scope(remote,team,key,expires))
    if not isinstance(records,list) or len(records)!=1 or time()>=expires:
        raise ValueError()
    return records


def revoke(remote,uri):
    team,key=parse(uri)
    if send(remote,'link_revoke',team,link=key).get('revoked') is not True:
        raise ValueError()
