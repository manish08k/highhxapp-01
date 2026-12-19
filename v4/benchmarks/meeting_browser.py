"""Measure real local HIGHHX guest video sessions with Chromium test media.

Run python3 benchmarks/meeting_browser.py --participants 2 3 4 --seconds 15
Needs Playwright, Chrome, cryptography and the room dependencies. For an isolated
LiveKit deployment, configure HIGHHX_LIVEKIT_* and explicitly pass --sfu.
--constrained applies Chrome's WebRTC network profile on every endpoint.
Measurements never include credentials, SDP, IP addresses or participant names.
"""
import argparse
import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import platform
import ssl
import statistics
import subprocess
import sys
import tempfile
from threading import Thread
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def tls(root):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'localhost')])
    now=dt.datetime.now(dt.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name)
          .public_key(key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(hours=2))
          .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),False)
          .sign(key,hashes.SHA256()))
    pem=root/'.tls.pem'
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())+cert.public_bytes(serialization.Encoding.PEM))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(pem)
    pem.unlink()
    return context


STATS="""async ()=>{
 const stats={frames:0,audio:0,video:0,rtt:[],lost:0,received:0,freezes:0};
 for(const pc of window.measuredConnections){
   if(pc.connectionState!=='connected')continue;
   for(const row of (await pc.getStats()).values()){
     if(row.type==='candidate-pair'&&row.nominated&&row.state==='succeeded'&&Number.isFinite(row.currentRoundTripTime))
       stats.rtt.push(1000*row.currentRoundTripTime);
     if(row.type!=='inbound-rtp')continue;
     stats.lost+=Math.max(0,row.packetsLost||0);stats.received+=row.packetsReceived||0;
     if(row.kind==='audio'&&row.packetsReceived>0)stats.audio++;
     if(row.kind==='video'&&row.framesDecoded>0){
       stats.video++;stats.frames+=row.framesDecoded;stats.freezes+=row.freezeCount||0;
     }
   }
 }
 return stats;
}"""


def resources(session):
    processes=session.send("SystemInfo.getProcessInfo")["processInfo"]
    ids=[str(p["id"]) for p in processes]+[str(os.getpid())]
    rss=None
    if os.name=="posix":
        result=subprocess.run(["ps","-o","rss=","-p",",".join(ids)],capture_output=True,text=True,timeout=5)
        values=result.stdout.split()
        if len(values)==len(ids) and all(v.isdigit() for v in values):
            rss=sum(map(int,values))*1024
    return {p["id"]:p["cpuTime"] for p in processes},time.process_time(),rss


def measure(browser,origin,store,n,seconds,constrained):
    room=store.action(dict(action="create",title="Measured conference"),True)["id"]
    pages=[]
    for i in range(n):
        page=browser.new_page(ignore_https_errors=True)
        page.set_default_timeout(15000)
        page.add_init_script("""window.measuredConnections=new Set();
           window.RTCPeerConnection=class extends RTCPeerConnection{
             constructor(...args){super(...args);window.measuredConnections.add(this);}
           };""")
        if constrained:
            session=page.context.new_cdp_session(page)
            session.send('Network.enable')
            session.send('Network.emulateNetworkConditions',dict(offline=False,latency=120,
                         downloadThroughput=500000,uploadThroughput=125000,packetLoss=3,packetQueueLength=50))
        invite=store.action(dict(action="invite",role="editor",room=room),True)["invitation"]
        page.goto(origin+"/#"+invite)
        page.locator('[name=name]').fill("Participant "+str(i+1))
        page.locator("#join button").click()
        page.get_by_text("Join video call",exact=True).wait_for()
        pages.append(page)
    session=browser.new_browser_cdp_session()
    start=time.monotonic()
    for page in pages:
        page.get_by_text("Join video call",exact=True).click()
    def sample():
        return [page.evaluate(STATS) for page in pages]
    def connected(stats):
        return all(min(s["video"],s["audio"])>=n-1 for s in stats)
    while True:
        initial=sample()
        if connected(initial) or time.monotonic()-start>=45:break
        time.sleep(.5)
    ready=time.monotonic()
    baseline=resources(session)
    peak=baseline[2]
    rtts=[]
    minima=[]
    frames=[s["frames"] for s in initial]
    seen=[ready]*n
    longest=0
    while True:
        data=sample()
        for i,row in enumerate(data):
            clock=time.monotonic()
            if row["frames"]>frames[i]:
                frames[i]=row["frames"]
                seen[i]=clock
            longest=max(longest,clock-seen[i])
            rtts.extend(row['rtt'])
        minima.append(min(min(row['audio'],row['video']) for row in data))
        end=resources(session)
        if end[2] is not None:peak=max(peak or 0,end[2])
        elapsed=time.monotonic()-ready
        if elapsed>=seconds:break
        time.sleep(1)
    cpu=sum(max(0,total-baseline[0].get(pid,0)) for pid,total in end[0].items())
    received=sum(max(0,b['received']-a['received']) for a,b in zip(initial,data))
    lost=sum(max(0,b['lost']-a['lost']) for a,b in zip(initial,data))
    frames_delta=[b['frames']-a['frames'] for a,b in zip(initial,data)]
    return dict(participants=n,constrained=constrained,all_streams_ready_s=ready-start if connected(initial) else None,
                elapsed_s=elapsed,min_remote_stream_pairs=min(minima),decoded_frames_per_client=frames_delta,
                max_sampled_client_video_stall_s=longest,
                connected_throughout=connected(initial) and min(minima)>=n-1 and min(frames_delta)>0,
                median_ice_rtt_ms=statistics.median(rtts) if rtts else None,
                p95_ice_rtt_ms=statistics.quantiles(rtts,n=100,method='inclusive')[94] if len(rtts)>1 else None,
                received_packets=received,lost_packets=lost,loss_ratio=lost/(received+lost) if received+lost else None,
                browser_cpu_cores=cpu/elapsed,server_and_driver_cpu_cores=(end[1]-baseline[1])/elapsed,
                peak_sampled_total_rss_bytes=peak)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--participants',type=int,nargs='+',default=[2,3,4])
    parser.add_argument('--seconds',type=int,default=15)
    parser.add_argument('--browser',default='chrome')
    parser.add_argument('--constrained',action='store_true')
    parser.add_argument('--sfu',action='store_true')
    args=parser.parse_args()
    if args.sfu and not all(os.getenv("HIGHHX_LIVEKIT_"+k) for k in ("URL","KEY","SECRET")):
        parser.error("Configure an isolated LiveKit deployment.")
    if not args.sfu:
        for key in ('HIGHHX_LIVEKIT_URL','HIGHHX_ICE_URLS','HIGHHX_TURN_SECRET'):
            os.environ.pop(key,None)
    if not 5<=args.seconds<=3600 or any(not 2<=n<=(12 if args.sfu else 4) for n in args.participants):
        parser.error('Choose 5–3600 seconds and 2–4 direct or 2–12 SFU guests.')
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory() as temp,sync_playwright() as pw:
        root=Path(temp)
        os.environ['NOTES_DIR']=temp
        from highhxapp.collaboration_http import RoomHTTPServer
        from highhxapp.collaboration_store import CollaborationStore
        for n in args.participants:
            path=root/str(n);path.mkdir(exist_ok=True)
            store=CollaborationStore(path)
            with RoomHTTPServer(('127.0.0.1',0),store,'',tls(root)) as server:
                server.origin='https://127.0.0.1:'+str(server.server_port)
                worker=Thread(target=server.serve_forever,daemon=True)
                worker.start()
                try:
                    browser=pw.chromium.launch(channel=args.browser,args=['--use-fake-device-for-media-stream',
                        '--use-fake-ui-for-media-stream','--disable-background-timer-throttling',
                        '--disable-renderer-backgrounding','--autoplay-policy=no-user-gesture-required'])
                    try:
                        report=measure(browser,server.origin,store,n,args.seconds,args.constrained)
                        print(json.dumps(dict(browser=browser.version,platform=platform.platform(),sfu=args.sfu,
                              media='Chromium generated input',**report)),flush=True)
                    finally:browser.close()
                finally:server.shutdown();worker.join()


if __name__=='__main__':
    main()
