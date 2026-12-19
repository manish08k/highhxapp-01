"""Local room SQLite delivery. Excludes HTTPS, polling and browser rendering."""
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def run():
    with tempfile.TemporaryDirectory() as folder:
        os.environ["NOTES_DIR"]=folder
        from highhxapp.collaboration_store import CollaborationStore
        store=CollaborationStore(Path(folder))
        room=store.action(dict(action="create",title="Performance"),True)["id"]
        members=[]
        for i in range(8):
            code=store.action(dict(action="invite",role="editor",room=room),True)["invitation"]
            members.append(store.action(dict(action="join",invitation=code,name=f"Worker {i}"))["token"])

        def send(index):
            data=dict(action="send",room=room,nonce=str(index),body=f"Release checklist {index}")
            token=members[index%len(members)]
            start=time.perf_counter()
            result=store.action(data,token=token)
            latency=time.perf_counter()-start
            if store.action(data,token=token)!=result:
                raise RuntimeError("Duplicate delivery")
            return latency*1000

        start=time.perf_counter()
        cpu=time.process_time()
        with ThreadPoolExecutor(max_workers=8) as pool:
            latencies=list(pool.map(send,range(320)))
        elapsed=time.perf_counter()-start
        used=time.process_time()-cpu
        seen=[]
        before=2**63-1
        while True:
            page=store.action(dict(action="history",room=room,before=before),token=members[0])
            if not page:
                break
            seen.extend(r["id"] for r in reversed(page))
            before=page[0]["id"]
        if len(seen)!=320 or seen!=sorted(set(seen),reverse=True):
            raise RuntimeError("Delivery order or count mismatch")
        return dict(platform=platform.platform(),python=platform.python_version(),writers=8,
                    messages=len(seen),replays=320,elapsed_seconds=round(elapsed,3),
                    cpu_seconds=round(used,3),median_write_ms=round(statistics.median(latencies),3),
                    p95_write_ms=round(statistics.quantiles(latencies,n=100)[94],3),
                    database_bytes=store.db.path.stat().st_size)


if __name__=="__main__":
    print(json.dumps(run()))
