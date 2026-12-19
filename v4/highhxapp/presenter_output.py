"""Explicit owner-only camera and microphone output through LiveKit Egress."""
import asyncio
import os
import re
from threading import Lock
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

from . import meet_sfu
from .room_services import policy_for

LOCK=Lock()
SCHEMA=("""CREATE TABLE presenter_jobs(
    id TEXT PRIMARY KEY,room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    channel TEXT NOT NULL,identity TEXT NOT NULL,mode TEXT NOT NULL,
    started REAL NOT NULL,state TEXT NOT NULL,object_key TEXT NOT NULL)""",
    "CREATE INDEX presenter_room ON presenter_jobs(room,started)")
ACTIVE=('EGRESS_STARTING','EGRESS_ACTIVE','EGRESS_ENDING')


def options():
    modes=[]
    if re.fullmatch('[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]',os.getenv('HIGHHX_RECORD_BUCKET','')) and os.getenv('HIGHHX_RECORD_REGION'):
        modes.append('record')
    raw=os.getenv('HIGHHX_LIVE_RTMPS','')
    try:
        url=urlsplit(raw)
        if url.port==0 or any(c.isspace() or not c.isprintable() for c in raw):
            return modes
    except ValueError:
        return modes
    if url.scheme=='rtmps' and url.hostname and url.username is None and not url.fragment and len(url.path)>1:
        modes.append('stream')
    return modes


def build(api,channel,identity,mode,path):
    if mode not in options():
        raise ValueError('Output destination unavailable.')
    req=api.ParticipantEgressRequest(room_name='highhx-'+channel,identity=identity,screen_share=False)
    if mode=='record':
        req.file_outputs.add(file_type=api.EncodedFileType.MP4,filepath=path,
            s3=api.S3Upload(bucket=os.environ['HIGHHX_RECORD_BUCKET'],region=os.environ['HIGHHX_RECORD_REGION']))
    else:
        req.stream_outputs.add(protocol=api.StreamProtocol.RTMP,urls=[os.environ['HIGHHX_LIVE_RTMPS']])
    return req


async def execute(db,origin,room,channel,identity,op,mode):
    from livekit import api
    import aiohttp
    async with api.LiveKitAPI(origin,os.environ['HIGHHX_LIVEKIT_KEY'],os.environ['HIGHHX_LIVEKIT_SECRET'],
            timeout=aiohttp.ClientTimeout(total=15)) as client:
        service=client.egress
        listing=await service.list_egress(api.ListEgressRequest(room_name='highhx-'+channel))
        jobs=[item for item in listing.items if item.HasField('participant') and item.participant.identity==identity]
        active=[j for j in jobs if api.EgressStatus.Name(j.status) in ACTIVE]
        if op=='start':
            if active:
                raise ValueError('Output already running.')
            await client.room.get_participant(api.RoomParticipantIdentity(room='highhx-'+channel,identity=identity))
            path='highhx/'+room+'/'+uuid4().hex+'.mp4'
            job=await service.start_participant_egress(build(api,channel,identity,mode,path))
            jobs.append(job)
        elif op=='stop':
            for item in active:
                jobs.append(await service.stop_egress(api.StopEgressRequest(egress_id=item.egress_id)))
        with db.transaction() as conn:
            for item in jobs:
                req=item.participant
                output='stream' if req.stream_outputs else 'record'
                filename=req.file_outputs[0].filepath if req.file_outputs else ''
                if not re.fullmatch(r'highhx/[a-f0-9]{32}/[a-f0-9]{32}\.mp4',filename):
                    filename=''
                conn.execute("""INSERT INTO presenter_jobs VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET state=excluded.state""",
                    (item.egress_id,room,channel,identity,output,item.started_at/1e9 or time(),
                     api.EgressStatus.Name(item.status),filename))
            return {'jobs':[dict(row) for row in conn.execute("""SELECT mode,state,started,object_key
                FROM presenter_jobs WHERE room=? AND identity=? ORDER BY started DESC LIMIT 20""",(room,identity))]}


def action(store,data):
    room,identity,op,mode=(data.get(k) for k in ('room','identity','op','mode'))
    if (not isinstance(room,str) or not isinstance(identity,str) or op not in ('start','stop','status')
            or op=='start' and (mode not in ('stream','record') or data.get('consent') is not True)):
        raise ValueError('Check presenter output settings and consent.')
    origin=meet_sfu.endpoint()
    if not origin or not LOCK.acquire(blocking=False):
        raise ValueError('Presenter controls unavailable or busy.')
    try:
        with store.db.transaction() as db:
            grant=db.execute("""SELECT channel FROM sfu_grants WHERE room=? AND identity=? AND origin=?
                AND member='owner' AND device IS NULL AND revoked=0""",(room,identity,origin)).fetchone()
            if not grant:
                raise ValueError('Only an admitted workspace owner can manage their own presenter feed.')
            if op=='start' and db.execute("SELECT encrypted_media FROM rooms WHERE id=?",(room,)).fetchone()[0]:
                raise ValueError('Server output is disabled for end-to-end encrypted meetings.')
            if op=='start' and (mode not in options() or policy_for(db,room)['record_mode']=='off'):
                raise ValueError('Output disabled by room policy or server configuration.')
            if op!='status':
                store.log(db,room,'Owner','presenter '+op+(' '+mode+' consented' if op=='start' else ''))
        try:
            return asyncio.run(execute(store.db,origin,room,grant['channel'],identity,op,mode))
        except Exception:
            raise ValueError('Cannot confirm LiveKit output. Check status and the Egress worker before retrying.') from None
    finally:
        LOCK.release()
