"""Offline end-to-end check. Supply a permitted speech file, model and expected phrase."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def check():
    parser=argparse.ArgumentParser()
    parser.add_argument("speech",type=Path)
    parser.add_argument("expected")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        os.environ["NOTES_DIR"]=folder
        from highhxapp.background_jobs import BackgroundJobs
        from highhxapp.collaboration_store import CollaborationStore
        from highhxapp import recording_library as library, meeting_transcription as speech
        root=Path(folder)
        store=CollaborationStore(root)
        room=store.action(dict(action="create",title="Test"),True)["id"]
        path=root/"sample.webm"
        subprocess.run([speech.engines()[0],"-nostdin","-v","error","-i",str(args.speech.resolve()),
                        "-vn","-c:a","libopus",str(path)],check=True,timeout=60)
        with path.open("rb") as stream:
            key=library.save(store,room,path.name,1,stream,path.stat().st_size)["id"]
        errors=[]
        queue=BackgroundJobs(root,{"transcription":lambda ctx,data:speech.transcribe(ctx,store,data)},errors.append)
        fields=dict(room=room,id=key)
        job=queue.action(dict(action="enqueue",kind="transcription",payload=fields))
        start=time.monotonic()
        queue.execute(queue.take())
        result=queue.action(dict(action="get",id=job["id"]))
        if result["state"]!="completed":
            raise ValueError(result["detail"])
        timed=library.manage(store,dict(action="captions",**fields))["vtt"]
        if args.expected.casefold() not in timed.casefold() or args.expected.casefold() in str(result).casefold():
            raise ValueError("Transcript match or queue privacy check failed.")
        library.manage(store,dict(action="delete",confirmed=True,**fields))
        with store.db.transaction() as db:
            if db.execute("SELECT count(*) FROM local_captions").fetchone()[0]:
                raise ValueError("Caption retention check failed.")
        print("Caption, queue privacy and deletion checks passed in",round(time.monotonic()-start,3),"seconds")


if __name__=="__main__":
    check()
