import json
from io import BytesIO
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest

from test_workspace import request,runtime
from highhxapp import recording_library as library
from highhxapp.collaboration_store import CollaborationStore


class LibraryTests(unittest.TestCase):
    def test_room_archive(self):
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as folder:
            store=CollaborationStore(Path(folder))
            with patch.object(runtime,"COLLABORATION",store):
                room=store.action(dict(action="create",title="Team"),True)["id"]
                other=store.action(dict(action="create",title="Other"),True)["id"]
                store.action(dict(action="send",room=other,nonce="b",body="excluded"),True)
                store.action(dict(action="post_file",room=room,nonce="a",body="included",
                                  name="document.txt",content="YWJj"),True)
                old=store.action(dict(action="send",room=room,nonce="c",body="expired"),True)
                store.action(dict(action="set_policy",room=room,days=1,hold=False,announcements=False,locked=False,description=""),True)
                with store.db.transaction() as db:
                    db.execute("UPDATE messages SET sent=1 WHERE id=?",(old["id"],))
                path="/api/room_export?room="+room
                self.assertEqual(request("POST",path,b"",cookie=False)[0],403)
                code,headers,raw=request("POST",path,b"")
                self.assertEqual(code,200,raw[:100])
                self.assertIn("no-store",headers["Cache-Control"])
                with ZipFile(BytesIO(raw)) as archive:
                    self.assertEqual(json.loads(archive.read("room.json"))["messages"],1)
                    record=json.loads(archive.read("messages.jsonl"))
                    self.assertEqual(record["body"],"included")
                    self.assertNotIn("nonce",record)
                    self.assertEqual(archive.read(record["attachment"]["path"]),b"abc")

    def test_owner_file(self):
        with tempfile.TemporaryDirectory() as folder:
            store=CollaborationStore(Path(folder))
            with patch.object(runtime,"COLLABORATION",store):
                room=store.action(dict(action="create",title="Team"),True)["id"]
                other=store.action(dict(action="create",title="Other"),True)["id"]
                data=b"\x1a\x45\xdf\xa3webm"+bytes(range(256))
                upload="/api/recording_import?room="+room
                header={"X-Recording-Name":"demo.webm"}
                self.assertEqual(request("POST",upload,data,cookie=False,**header)[0],403)
                self.assertEqual(request("POST",upload,b"invalid"*20,**header)[0],400)
                with self.assertRaises(ValueError):
                    library.save(store,room,"demo.webm",1,BytesIO(data),len(data)+1)
                code,_,raw=request("POST",upload,data,**header)
                self.assertEqual(code,200,raw)
                key=json.loads(raw)["id"]
                fields=dict(id=key,room=room)
                url="/api/recording_file?room="+room+"&id="+key
                self.assertEqual(request("GET",url,cookie=False)[0],403)
                class Guest(runtime.H):
                    role="viewer"
                self.assertNotEqual(request("GET",url,handler=Guest)[0],200)
                self.assertNotEqual(request("POST",upload,data,handler=Guest,**header)[0],200)
                self.assertNotEqual(request("POST","/api/recordings",dict(action="list",room=room),handler=Guest)[0],200)
                self.assertEqual(request("GET",url.replace(room,other))[0],400)
                code,headers,body=request("GET",url,Range="bytes=4-7")
                self.assertEqual((code,body),(206,b"webm"))
                self.assertIn("no-store",headers["Cache-Control"])
                self.assertEqual(request("GET",url,Range="bytes=500-")[0],416)
                def manage(action,**extras):
                    return request("POST","/api/recordings",dict(action=action,**fields,**extras))
                chapter=dict(title="Opening",start_ms=0,end_ms=500)
                self.assertEqual(manage("add_chapter",**chapter)[0],200)
                reopened=CollaborationStore(store.root)
                self.assertEqual(library.manage(reopened,dict(action="chapters",**fields))[0]["title"],"Opening")
                self.assertEqual(request("POST","/api/recordings",dict(action="chapters",**fields),cookie=False)[0],403)
                self.assertEqual(manage("add_chapter",**chapter)[0],400)
                self.assertEqual(manage("add_chapter",title="Overlap",start_ms=200,end_ms=600)[0],400)
                self.assertEqual(manage("add_chapter",title="Invalid",start_ms=5,end_ms=1)[0],400)
                self.assertEqual(request("POST","/api/recordings",dict(action="chapters",room=other,id=key))[0],400)
                self.assertEqual(manage("verify")[0],200)
                path,_=library.lookup(store,room,key)
                path.write_bytes(data[:-1]+b"a")
                self.assertEqual(manage("verify")[0],400)
                path.write_bytes(data)
                self.assertEqual(manage("verify")[0],200)
                self.assertEqual(manage("delete")[0],400)
                self.assertEqual(manage("retain",days=0)[0],200)
                self.assertIsNone(json.loads(manage("list")[2])[0]["expires"])
                self.assertEqual(manage("delete",confirmed=True)[0],200)
                self.assertFalse(path.exists())
                with store.db.transaction() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM recording_chapters").fetchone()[0],0)
                key=library.save(store,room,"expires.webm",1,BytesIO(data),len(data))["id"]
                path,_=library.lookup(store,room,key)
                with patch.object(library,"time",return_value=10**11):
                    with self.assertRaises(ValueError):
                        library.lookup(store,room,key)
                    library.cleanup(store)
                self.assertFalse(path.exists())

    def test_caption_authorization(self):
        with tempfile.TemporaryDirectory() as folder:
            store=CollaborationStore(Path(folder))
            with patch.object(runtime,"COLLABORATION",store):
                one,two=[store.action(dict(action="create",title=name),True)["id"] for name in ("One","Two")]
                data=b"\x1a\x45\xdf\xa3webm"+bytes(range(32))
                key=library.save(store,one,"test.webm",1,BytesIO(data),len(data))["id"]
                with store.db.transaction() as db:
                    db.execute("INSERT INTO local_captions VALUES(?,?,?,?,?)",(key,"example",0,"en","private transcript"))
                fields=dict(action="captions",room=one,id=key)
                self.assertEqual(request("POST","/api/recordings",fields,cookie=False)[0],403)
                self.assertEqual(request("POST","/api/recordings",dict(fields,room=two))[0],400)
                self.assertEqual(json.loads(request("POST","/api/recordings",fields)[2])["vtt"],"private transcript")
                with self.assertRaises(ValueError):
                    library.manage(store,dict(fields,action="remove_captions"))
                library.manage(store,dict(fields,action="remove_captions",confirmed=True))
                with self.assertRaises(ValueError):
                    library.manage(store,fields)

    def test_caption_cancellation_and_missing_model(self):
        from highhxapp.meeting_transcription import run,engines
        from highhxapp.background_jobs import JobContext,JobCancelled
        from threading import Event
        import os,sys
        with patch.dict(os.environ,HIGHHX_WHISPER_MODEL=""):
            with self.assertRaises(ValueError):
                engines()
        cancelled=Event()
        cancelled.set()
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(JobCancelled):
                run(JobContext(None,"job",cancelled),[sys.executable,"-c","import time;time.sleep(30)"],
                    60,Path(folder)/"temporary",1024)
