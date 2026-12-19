import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

from highhxapp.collaboration_store import CollaborationStore, SCHEMA
from highhxapp.local_database import LocalDatabase
from highhxapp.project_store import ProjectStore


@unittest.skipUnless(importlib.util.find_spec("pycrdt"), "requires collaboration extra")
class RoomTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = CollaborationStore(self.root)
        with LocalDatabase(self.store.db.path, SCHEMA[:-1]).transaction() as db:
            db.execute("INSERT INTO spaces VALUES ('legacy','old')")
        self.room = self.owner("create", title="team")["id"]
        with self.store.db.transaction() as db:
            self.assertTrue(db.execute("SELECT * FROM spaces WHERE id='legacy'").fetchone())

    def owner(self, action, **fields):
        return self.store.action(dict(action=action, room=getattr(self, "room", ""), **fields), True)

    def invite(self, role):
        return self.owner("invite", role=role)["invitation"]

    def guest(self, role):
        user = self.store.action(dict(action="join", name="Robin", invitation=self.invite(role)))
        return lambda action, **fields: self.store.action(
            {"action":action,"room":self.room,**fields}, token=user["token"])

    def test_migration_from_room_v9_and_restore(self):
        import shutil
        from highhxapp.collaboration_store import digest
        folder=self.root/"migration"
        folder.mkdir()
        path=folder/"legacy.sqlite3"
        with LocalDatabase(path,SCHEMA[:9]).transaction() as db:
            db.execute("INSERT INTO spaces VALUES ('space','Engineering')")
            db.execute("INSERT INTO rooms VALUES ('room','History','','',0,'Original','space')")
            db.execute("""INSERT INTO members(id,room,name,role,token) VALUES
                       ('member','room','Guest','viewer',?)""",(digest("x"*40),))
            db.execute("INSERT INTO room_policy VALUES ('room',7,1,1,1,'Legacy')")
        with LocalDatabase(path,SCHEMA).transaction() as db:
            policy=dict(db.execute("SELECT * FROM room_policy").fetchone())
            self.assertEqual([policy[k] for k in ("days","hold","announcements","locked","description")],
                             [7,1,1,1,"Legacy"])
            self.assertEqual([policy[k] for k in ("waiting","webinar","restrict_share")],[0,0,0])
            self.assertEqual(CollaborationStore.identity(db,"room",False,"x"*40)["role"],"viewer")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],len(SCHEMA))
        backup,=list((folder/".highhx-db-migrations").glob("legacy-v9-*.sqlite3"))
        restored=folder/"restore.sqlite3"
        shutil.copyfile(backup,restored)
        with LocalDatabase(restored,SCHEMA[:9]).transaction() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],9)
            self.assertEqual(db.execute("SELECT markdown FROM rooms").fetchone()[0],"Original")
            self.assertEqual(db.execute("SELECT token FROM members").fetchone()[0],digest("x"*40))
        with LocalDatabase(restored,SCHEMA).transaction() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM room_policy").fetchone()),policy)

    def test_delivery(self):
        guest = self.guest("commenter")
        first = guest("send", nonce="a", body="Ship")
        self.assertEqual(first, guest("send", nonce="a", body="Ship"))
        with self.assertRaises(ValueError):
            guest("send", nonce="a", body="different")
        viewer = self.guest("viewer")
        with self.assertRaises(ValueError):
            viewer("send", nonce="b", body="denied")
        with self.assertRaises(ValueError):
            guest("history", room=self.owner("create", title="private")["id"])
        self.owner("send", nonce="b", body="reply", parent=first["id"])
        self.assertEqual(viewer("history")[1]["parent"], first["id"])
        guest("edit_message", **first, revision=1, body="Updated")
        self.owner("pin", **first, revision=2)
        self.assertTrue(guest("history",query="updated")[0]["pinned"])
        guest("delete_message", **first, revision=3)
        self.assertEqual(viewer("history")[0]["body"], "")

    def test_conversion(self):
        projects = ProjectStore(self.root)
        project = projects.action(dict(action="create",name="Build"))["id"]
        guest = self.guest("editor")
        fields = dict(**guest("send",nonce="a",body="Review"), project=project,revision=1,assignee="Sam")
        with self.assertRaises(ValueError):
            guest("to_task",**fields)
        self.assertTrue(self.owner("to_task",**fields)["created"])
        self.assertFalse(self.owner("to_task",**fields)["created"])
        tasks = projects.action(dict(action="load",project=project))["tasks"]
        self.assertEqual([t["assignee"] for t in tasks], ["Sam"])

    def test_quiet_schedule(self):
        from highhxapp.room_inbox import quiet_now
        from unittest.mock import patch
        self.assertTrue(quiet_now("22:00","06:00","Asia/Kolkata",0))
        self.assertFalse(quiet_now("22:00","06:00","Asia/Kolkata",1800))
        guest=self.guest("editor")
        params=dict(mode="all",keywords="",quiet_until=0,receipts=False,quiet_start="22:00",quiet_end="06:00")
        with self.assertRaises(ValueError):
            guest("preferences",zone="../zone",**params)
        guest("preferences",zone="Asia/Kolkata",**params)
        item=self.owner("send",body="wake",nonce="wake")
        with patch("highhxapp.room_inbox.time",return_value=1):
            self.assertIsNone(guest("feed")["alert"])
        with patch("highhxapp.room_inbox.time",return_value=1800):
            self.assertEqual(guest("feed")["alert"],item["id"])

    def test_inbox(self):
        guest=self.guest("editor")
        guest("preferences",mode="mentions",quiet_until=0,keywords="build",receipts=False)
        msg=self.owner("send",body="hello",nonce="m")
        self.assertIsNone(guest("feed")["alert"])
        guest("mark_read",cursor=msg["id"])
        self.assertEqual(self.owner("feed")["rows"][0]["seen"],0)
        item=self.owner("post_file",body="build",content="YWJj",name="report.txt",nonce="file")
        feed=guest("feed",query="file:report")
        self.assertEqual(feed["unread"],1)
        self.assertEqual(feed["alert"],item["id"])
        self.assertEqual(len(feed["rows"]),1)
        guest("preferences",mode="mute",quiet_until=0,keywords="",receipts=True)
        guest("mark_read",cursor=item["id"])
        self.assertEqual(self.owner("feed")["rows"][-1]["seen"],1)
        self.assertEqual(guest("feed")["unread"],0)

    @unittest.skipUnless(importlib.util.find_spec("livekit"),"requires conferencing extra")
    def test_sfu_scope(self):
        from unittest.mock import patch
        from livekit import api
        secret="test-only-signing-secret-for-room-grants"
        with patch.dict(os.environ,HIGHHX_LIVEKIT_URL="wss://sfu.example.org",
                        HIGHHX_LIVEKIT_KEY="demo",HIGHHX_LIVEKIT_SECRET=secret):
            verifier=api.TokenVerifier("demo",secret)
            guest=self.guest("editor")
            viewer=self.guest("viewer")
            self.assertFalse(viewer("sfu_ticket",peer="viewer")["publish"])
            self.owner("set_policy",days=0,hold=False,announcements=False,locked=False,
                       waiting=True,webinar=True,description="")
            with self.assertRaises(ValueError):
                guest("sfu_ticket",peer="p")
            guest("knock",peer="p")
            self.owner("admission",peer="p",allow=True)
            ticket=guest("sfu_ticket",peer="p")
            claims=verifier.verify(ticket["token"])
            self.assertEqual(claims.video.room,"highhx-"+self.room)
            self.assertFalse(claims.video.can_publish)
            self.assertFalse(claims.video.can_publish_data)
            self.assertFalse(claims.video.room_admin)
            self.assertTrue(claims.video.can_subscribe)
            with self.assertRaises(ValueError):
                guest("sfu_ticket",peer="p")
            self.assertTrue(self.owner("sfu_ticket",peer="host")["publish"])
            with self.assertRaises(ValueError):
                guest("call_join",peer="other")

            from highhxapp import meet_sfu
            from time import time
            self.owner("member",user=guest("state")["user"],role="revoke")
            self.assertEqual(self.owner("directory")["removals"]["pending"],1)
            now=time()
            with patch.object(meet_sfu,"reconcile",return_value=[OSError()]) as failed:
                with self.assertRaises(ValueError):
                    meet_sfu.drain(self.store.db,now)
                self.assertEqual(self.owner("directory")["removals"]["retrying"],1)
                rows=failed.call_args.args[1]
                self.assertEqual([(r["room"],r["identity"],r["revoked"]) for r in rows],
                                 [(self.room,ticket["identity"],1)])
            with patch.object(meet_sfu,"reconcile",return_value=[True]) as retry:
                meet_sfu.drain(self.store.db,now+1)
                retry.assert_not_called()
                meet_sfu.drain(self.store.db,now+11)
                retry.assert_called_once()
                retry.return_value=[True,False,False]
                meet_sfu.drain(self.store.db,now+200)
                self.assertEqual(retry.call_count,2)
            with self.store.db.transaction() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM sfu_grants WHERE revoked").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM sfu_grants").fetchone()[0],2)

            viewer("logout")
            self.assertEqual(self.owner("directory")["removals"]["pending"],1)

    @unittest.skipUnless(importlib.util.find_spec("livekit"),"requires conferencing extra")
    def test_livekit_host_removal(self):
        from unittest.mock import patch
        with patch.dict(os.environ,HIGHHX_LIVEKIT_URL="wss://sfu.example.org",
                        HIGHHX_LIVEKIT_KEY="testing",HIGHHX_LIVEKIT_SECRET="a"*40):
            guest=self.guest("admin")
            identity=guest("sfu_ticket",peer="p")["identity"]
            self.assertTrue(guest("sfu_status",identity=identity)["admitted"])
            self.assertFalse(self.guest("editor")("sfu_status",identity=identity)["admitted"])
            with self.assertRaises(ValueError):
                guest("sfu_remove",identity=identity)
            other=self.owner("create",title="other")["id"]
            with self.assertRaises(ValueError):
                self.store.action(dict(action="sfu_remove",room=other,identity=identity),True)
            self.assertTrue(self.owner("sfu_remove",identity=identity)["queued"])
            self.assertFalse(guest("sfu_status",identity=identity)["admitted"])
            self.assertEqual(self.owner("directory")["removals"]["pending"],1)

    @unittest.skipUnless(importlib.util.find_spec("livekit"),"requires conferencing extra")
    def test_livekit_events(self):
        from unittest.mock import patch
        from livekit import api
        from highhxapp.meet_sfu import webhook
        import json,hashlib,base64,time
        now=int(time.time())
        secret="b"*40
        with patch.dict(os.environ,HIGHHX_LIVEKIT_URL="wss://sfu.example.org",
                        HIGHHX_LIVEKIT_KEY="testing",HIGHHX_LIVEKIT_SECRET=secret):
            guest=self.guest("editor")
            identity=guest("sfu_ticket",peer="p")["identity"]
            def send(event,offset,room=None,tamper=False):
                body=json.dumps(dict(event=event,id=event+str(offset),createdAt=now+offset,
                    room={"name":"highhx-"+(room or self.room)},
                    participant=dict(identity=identity,sid="PA_123",name="untrusted"))).encode()
                digest=base64.b64encode(hashlib.sha256(body).digest()).decode()
                token=api.AccessToken("testing",secret).with_sha256(digest).to_jwt()
                webhook(self.store.db,body+b" " if tamper else body,token,now+50)
            with self.assertRaises(ValueError):
                send("participant_joined",0,tamper=True)
            send("participant_joined",0,"different")
            send("participant_left",45)
            self.assertEqual(self.owner("attendance"),[])
            send("participant_joined",0)
            send("participant_joined",0)
            rows=self.owner("attendance")
            self.assertEqual(len(rows),1)
            self.assertEqual((rows[0]["name"],rows[0]["departed"]-rows[0]["joined"]),("Robin",45))
            with self.assertRaises(ValueError):
                guest("attendance")

    @unittest.skipUnless(importlib.util.find_spec("livekit"),"requires conferencing extra")
    def test_share_restriction(self):
        from unittest.mock import patch
        from livekit import api
        editor=self.guest("editor")
        admin=self.guest("admin")
        settings=dict(days=0,hold=False,announcements=False,locked=False,description="")
        self.assertTrue(editor("call_join",peer="a",ack=0)["share"])
        with self.assertRaises(ValueError):
            admin("set_policy",restrict_share=True,**settings)
        with self.assertRaises(ValueError):
            self.owner("set_policy",restrict_share="no",**settings)
        self.owner("set_policy",restrict_share=True,**settings)
        self.assertFalse(editor("call_poll",peer="a",ack=0)["share"])
        self.assertTrue(admin("call_join",peer="b",ack=0)["share"])
        with patch.dict(os.environ,HIGHHX_LIVEKIT_URL="wss://sfu.example.org",
                        HIGHHX_LIVEKIT_KEY="testing",HIGHHX_LIVEKIT_SECRET="a"*40):
            verifier=api.TokenVerifier("testing","a"*40)
            restricted=editor("sfu_ticket",peer="c")
            self.assertFalse(restricted["share"])
            self.assertEqual(verifier.verify(restricted["token"]).video.can_publish_sources,["camera","microphone"])
            self.assertTrue(admin("sfu_ticket",peer="d")["share"])
            self.owner("set_policy",restrict_share=False,**settings)
            device=editor("sfu_ticket",peer="e")
            self.assertTrue(device["share"])
            self.owner("set_policy",restrict_share=True,**settings)
            self.assertFalse(editor("sfu_status",identity=device["identity"])["admitted"])

    def test_breakouts(self):
        first,second=self.guest("editor"),self.guest("admin")
        uid=first("state")["user"]
        with self.assertRaises(ValueError):
            second("assign_breakouts",epoch="",assignments={uid:1})
        with self.assertRaises(ValueError):
            self.owner("assign_breakouts",epoch="",assignments={"unknown":2})
        first("call_join",peer="old")
        epoch=self.owner("assign_breakouts",epoch="",assignments={uid:1,"owner":1})["epoch"]
        with self.assertRaises(ValueError):
            self.owner("assign_breakouts",epoch="",assignments={})
        with self.assertRaises(ValueError):
            first("call_poll",peer="old")
        self.assertEqual(first("state")["seat"]["group"],1)
        self.assertEqual(second("state")["seat"]["group"],0)
        first("call_join",peer="a")
        self.assertEqual(second("call_join",peer="b",group=1)["peers"],[])
        self.assertEqual(self.owner("call_join",peer="host")["peers"][0]["id"],"a")
        with self.assertRaises(ValueError):
            second("signal",peer="b",target="a",kind="offer",value="wrong group")
        self.owner("assign_breakouts",epoch=epoch,assignments={})
        self.assertEqual(first("state")["seat"]["group"],0)
        first("call_join",peer="a")
        self.assertEqual(second("call_join",peer="b")["peers"][0]["id"],"a")
        self.assertTrue(any(row["reason"]=="regrouped" for row in self.owner("attendance")))

    @unittest.skipUnless(importlib.util.find_spec("livekit"),"requires conferencing extra")
    def test_sfu_breakouts(self):
        from unittest.mock import patch
        from livekit import api
        first,second=self.guest("editor"),self.guest("editor")
        uid=first("state")["user"]
        with patch.dict(os.environ,HIGHHX_LIVEKIT_URL="wss://sfu.example.org",
                        HIGHHX_LIVEKIT_KEY="testing",HIGHHX_LIVEKIT_SECRET="a"*40):
            verifier=api.TokenVerifier("testing","a"*40)
            initial=first("sfu_ticket",peer="a")
            epoch=self.owner("assign_breakouts",epoch="",assignments={uid:2})["epoch"]
            self.assertFalse(first("sfu_status",identity=initial["identity"])["admitted"])
            a=first("sfu_ticket",peer="a")
            b=second("sfu_ticket",peer="b",group=2)
            scope=verifier.verify(a["token"]).video.room
            self.assertEqual(scope,"highhx-"+self.room+"-"+epoch+"-2")
            self.assertNotEqual(scope,verifier.verify(b["token"]).video.room)
            self.owner("assign_breakouts",epoch=epoch,assignments={})
            self.assertFalse(first("sfu_status",identity=a["identity"])["admitted"])
            self.assertFalse(second("sfu_status",identity=b["identity"])["admitted"])

    def test_revoke_one_device(self):
        from highhxapp.room_identity import issue
        guest=self.guest("admin")
        member=guest("state")["user"]
        with self.store.db.transaction() as db:
            one,two=[issue(db,member,"Passkey") for _ in range(2)]
        devices=self.owner("directory")["devices"]
        self.assertEqual(len(devices),2)
        self.assertNotIn(one["token"],str(devices))
        with self.assertRaises(ValueError):
            guest("end_device",id=one["device"])
        other=self.owner("create",title="Different workspace")["id"]
        with self.assertRaises(ValueError):
            self.store.action(dict(room=other,action="end_device",id=one["device"]),True)
        self.owner("end_device",id=one["device"])
        state=dict(action="state",room=self.room)
        with self.assertRaises(ValueError):
            self.store.action(state,token=one["token"])
        self.assertEqual(self.store.action(state,token=two["token"])["user"],member)
        self.assertEqual(guest("state")["user"],member)

    def test_guest_code(self):
        password="private test password"
        invite=self.owner("invite",role="viewer",password=password)
        def join(token,secret):
            return self.store.action(dict(action="join",invitation=token,name="Guest",password=secret))
        for token in (invite["meetingCode"],invite["invitation"]):
            with self.assertRaises(ValueError):
                join(token,"incorrect password")
            with self.assertRaises(ValueError):
                join(token,"")
        with self.store.db.transaction() as db:
            self.assertNotIn(password,str(list(db.iterdump())))
            self.assertNotIn(invite["meetingCode"].replace("-",""),str(list(db.iterdump())))
        user=join(invite["meetingCode"].lower(),password)
        self.assertEqual(user["role"],"viewer")
        with self.assertRaises(ValueError):
            join(invite["invitation"],password)
        second=self.owner("invite",role="editor")
        self.assertEqual(join(second["invitation"],"")["room"],self.room)
        with self.assertRaises(ValueError):
            join(second["meetingCode"],"")
        with self.assertRaises(ValueError):
            self.owner("invite",role="editor",password="short")

    def test_posting_limits(self):
        from unittest.mock import patch
        from time import time
        now=int(time())
        settings=dict(days=0,hold=False,announcements=False,locked=False,description="")
        with self.assertRaises(ValueError):
            self.owner("set_policy",slow_seconds=-1,**settings)
        self.owner("set_policy",slow_seconds=10,repeat_seconds=60,**settings)
        guest=self.guest("editor")
        second=self.guest("editor")
        with patch("highhxapp.room_services.time",return_value=now):
            post=guest("send",body="Hello World",nonce="a")
            self.assertEqual(post,guest("send",body="Hello World",nonce="a"))
            with self.assertRaisesRegex(ValueError,"Room posting limit"):
                guest("send",body="Second",nonce="b")
            second("send",body="Second",nonce="a")
            guest("schedule_post",body="Deferred",due=now+2,nonce="c")
        with patch("highhxapp.room_services.time",return_value=now+3):
            row,=guest("scheduled")
            self.assertGreater(row["retry_after"],now+3)
            self.assertEqual(row["due"],now+2)
        with patch("highhxapp.room_services.time",return_value=now+15):
            self.assertEqual(guest("scheduled"),[])
            self.assertEqual(guest("history")[-1]["body"],"Deferred")
        with patch("highhxapp.room_services.time",return_value=now+30):
            with self.assertRaisesRegex(ValueError,"Room posting limit"):
                guest("send",body="hello   WORLD",nonce="d")
            self.owner("member",user=guest("state")["user"],role="admin")
            guest("send",body="hello   WORLD",nonce="d")

    def test_block_sender(self):
        reader=self.guest("editor")
        author=self.guest("editor")
        other=self.guest("editor")
        item=author("post_file",body="sensitive",content="YWJj",name="message.txt",nonce="file")
        reader("block_sender",id=item["id"])
        feed=reader("feed")
        self.assertEqual((feed["unread"],feed["rows"],feed["alert"]),(0,[],None))
        block,=feed["blocked"]
        self.assertEqual(reader("history",query="sensitive"),[])
        self.assertEqual(len(other("history",query="sensitive")),1)
        self.assertEqual(len(self.owner("history")),1)
        with self.assertRaises(ValueError):
            reader("fetch_post_file",id=item["id"])
        with self.assertRaises(ValueError):
            reader("mark_read",cursor=item["id"])
        with self.assertRaises(ValueError):
            other("unblock_sender",id=block["id"])
        with self.assertRaises(ValueError):
            reader("send",parent=item["id"],body="reply",nonce="a")
        other("send",parent=item["id"],body="reply",nonce="b")
        self.assertIsNone(reader("feed")["rows"][0]["parent"])
        reader("unblock_sender",id=block["id"])
        self.assertEqual(reader("feed")["unread"],2)
        self.assertEqual(reader("fetch_post_file",id=item["id"])["content"],"YWJj")

    def test_private_reports(self):
        guest=self.guest("editor")
        admin=self.guest("admin")
        message=admin("send",nonce="abc",body="issue")
        reason="private report body"
        guest("report_abuse",kind="message",id=message["id"],reason=reason)
        with self.assertRaises(ValueError):
            admin("reports")
        self.assertNotIn(reason,str(admin("state")))
        guest("call_join",peer="a")
        admin("call_join",peer="b")
        report=guest("report_abuse",kind="direct",peer="a",target="b",reason=reason)
        with self.assertRaises(ValueError):
            guest("report_abuse",kind="direct",peer="b",target="a",reason=reason)
        with self.assertRaises(ValueError):
            admin("resolve_report",id=report["id"],decision="reviewed")
        second=self.owner("create",title="Another")["id"]
        self.assertEqual(self.store.action(dict(room=second,action="reports"),True),[])
        with self.assertRaises(ValueError):
            self.store.action(dict(room=second,action="resolve_report",id=report["id"],decision="reviewed"),True)
        self.owner("resolve_report",id=report["id"],decision="reviewed")
        self.assertEqual(len(self.owner("reports")),2)
        self.assertNotIn(reason,str(self.owner("directory")["audit"]))
        self.owner("assign_breakouts",assignments={admin("state")["user"]:1},epoch="")
        with self.assertRaises(ValueError):
            guest("report_abuse",kind="direct",peer="a",target="b",reason=reason)

    def test_speaker_consent(self):
        from io import BytesIO
        from hashlib import sha256
        from highhxapp import recording_library as library
        host,guest=self.guest("admin"),self.guest("editor")
        host("call_join",peer="host")
        guest("call_join",peer="guest")
        req=host("recording",peer="host",decision="request",mode="audio",speakers=True)
        self.assertFalse(req["slots"])
        consent=dict(peer="guest",decision="approve",id=req["id"])
        with self.assertRaises(ValueError):
            guest("recording",**consent)
        self.assertFalse(guest("recording",speakers=True,**consent)["slots"])
        with self.assertRaises(ValueError):
            guest("recording",speakers=True,**consent)
        self.assertEqual(host("call_poll",peer="host")["recording"]["slots"],["host","guest"])
        guest("recording",peer="guest",decision="stop",id=req["id"])
        blob=b"\x1a\x45\xdf\xa3webm"+bytes(32)
        key=library.save(self.store,self.room,"a.webm",1,BytesIO(blob),len(blob))["id"]
        side=dict(version=1,consent=req["id"],digest=sha256(blob).hexdigest(),spans=[[0,0,500],[1,250,500]])
        def manage(action,**args):
            return library.manage(CollaborationStore(self.root),dict(room=self.room,id=key,action=action,**args))
        for invalid in [dict(consent="wrong"),dict(digest="wrong"),dict(spans=[[2,1,10]]),
                        dict(spans=[[0,1,10],[0,2,4]]),dict(spans=[[True,0,1]])]:
            with self.assertRaises(ValueError):
                manage("attach_speakers",timeline={**side,**invalid})
        self.assertEqual(manage("attach_speakers",timeline=side)["tracks"],2)
        with self.assertRaises(ValueError):
            manage("attach_speakers",timeline=side)
        with self.store.db.transaction() as db:
            db.execute("UPDATE speaker_consent SET created=1")
        self.store.maintain()
        with self.store.db.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM speaker_consent").fetchone()[0],0)
        vtt="WEBVTT\n\n00:00:00.000 --> 00:00:00.500\nHi\n\n00:00:00.500 --> 00:00:01.000\nSilence\n"
        with self.store.db.transaction() as db:
            db.execute("INSERT INTO local_captions VALUES(?, 'job', 1, 'en', ?)",(key,vtt))
        labeled=manage("captions",speakers=True)["vtt"]
        self.assertIn("[1 Robin / 2 Robin] Hi",labeled)
        self.assertIn("[Unattributed] Silence",labeled)
        self.assertEqual(manage("captions")["vtt"],vtt)
        manage("remove_speakers",confirmed=True)
        with self.assertRaises(ValueError):
            manage("captions",speakers=True)

    def test_recording_policy(self):
        host=self.guest("admin")
        settings=dict(days=0,hold=False,announcements=False,locked=False,description="")
        host("call_join",peer="host")
        self.assertTrue(host("recording",peer="host",decision="request",mode="audio")["active"])
        self.owner("set_policy",record_mode="owner",**settings)
        result=host("call_poll",peer="host")
        self.assertFalse(result["mayRecord"])
        self.assertIsNone(result["recording"])
        with self.assertRaises(ValueError):
            host("recording",peer="host",decision="request",mode="audio")
        self.assertTrue(self.owner("call_join",peer="local")["mayRecord"])
        self.owner("set_policy",record_mode="off",**settings)
        self.assertFalse(self.owner("call_poll",peer="local")["mayRecord"])
        with self.assertRaises(ValueError):
            self.owner("recording",peer="local",decision="request",mode="audio")

    def test_recording_consent(self):
        host=self.guest("admin")
        guest=self.guest("editor")
        host("call_join",peer="host")
        guest("call_join",peer="other")
        with self.assertRaises(ValueError):
            guest("recording",peer="other",decision="request",mode="video")
        request=host("recording",peer="host",decision="request",mode="audio")
        self.assertFalse(request["active"])
        with self.assertRaises(ValueError):
            guest("recording",peer="host",decision="approve",id=request["id"])
        self.assertTrue(guest("recording",peer="other",decision="approve",id=request["id"])["active"])
        guest("recording",peer="other",decision="stop",id=request["id"])
        self.assertIsNone(host("call_poll",peer="host")["recording"])
        second=host("recording",peer="host",decision="request",mode="video")
        with self.assertRaises(ValueError):
            guest("recording",peer="other",decision="approve",id=request["id"])
        guest("recording",peer="other",decision="approve",id=second["id"])
        late=self.guest("viewer")
        late("call_join",peer="late")
        self.assertIsNone(host("call_poll",peer="host")["recording"])
        self.owner("assign_breakouts",epoch="",assignments={guest("state")["user"]:1})
        with self.assertRaises(ValueError):
            guest("recording",peer="other",decision="approve",id=second["id"])

    def test_signal_retry(self):
        guest=self.guest("editor")
        self.owner("call_join",peer="a",ack=0)
        guest("call_join",peer="b",ack=0)
        for _ in range(2):
            guest("signal",peer="b",target="a",kind="offer",value="payload",nonce="retry")
        first=self.owner("call_poll",peer="a",ack=0)["signals"]
        self.assertEqual(len(first),1)
        self.assertEqual(first,self.owner("call_poll",peer="a",ack=0)["signals"])
        self.assertEqual([],self.owner("call_poll",peer="a",ack=first[0]["seq"])["signals"])

    def test_signaling(self):
        guest = self.guest("editor")
        self.owner("call_join",peer="a")
        guest("call_join",peer="b")
        with self.assertRaises(ValueError):
            guest("call_poll",peer="a")
        guest("signal",peer="b",target="a",kind="offer",value="payload")
        self.assertEqual(self.owner("call_poll",peer="a")["signals"][0]["value"],"payload")
        self.owner("member",user=guest("state")["user"],role="revoke")
        self.assertFalse(self.owner("call_poll",peer="a")["peers"])

    def test_admission_and_relay(self):
        from unittest.mock import patch
        guest=self.guest("editor")
        self.owner("set_policy",hold=False,days=0,description="",announcements=False,locked=False,waiting=True)
        with self.assertRaises(ValueError):
            guest("call_join",peer="device")
        self.assertEqual(guest("knock",peer="device")["state"],"waiting")
        self.assertEqual(self.owner("lobby")[0]["peer"],"device")
        with self.assertRaises(ValueError):
            guest("admission",peer="device",allow=True)
        self.owner("admission",peer="device",allow=True)
        with patch.dict(os.environ,HIGHHX_ICE_URLS="turns:relay.example.org:5349",HIGHHX_RELAY_ONLY="1",HIGHHX_TURN_SECRET="t"*36):
            config=guest("call_join",peer="device")["ice"]
            self.assertEqual(config["iceTransportPolicy"],"relay")
            self.assertNotIn("t"*36,str(config))
        guest("call_leave",peer="device")
        with self.assertRaises(ValueError):
            guest("call_join",peer="device")

    def test_team_projection(self):
        guest=self.guest("editor")
        other=self.guest("editor")
        projects=ProjectStore(self.root)
        project=projects.action(dict(action="create",name="Roadmap"))["id"]
        card=projects.action(dict(action="save_task",project=project,task=dict(title="Review",description="Private")))
        self.owner("create_team",name="Build")
        directory=self.owner("teams")
        team=directory["teams"][0]["id"]
        uid=directory["boards"][0]["uid"]
        member=guest("state")["user"]
        self.owner("team_member",team=team,member=member,enabled=True)
        self.owner("board_grant",team=team,uid=uid,access="read")
        self.assertEqual(other("boards"),[])
        with self.assertRaises(ValueError):
            other("board",uid=uid)
        with self.assertRaises(ValueError):
            guest("board_grant",team=team,uid=uid,access="move")
        self.assertNotIn("description",guest("board",uid=uid)["tasks"][0])
        change=dict(uid=uid,**card,revision=1,status="doing")
        with self.assertRaises(ValueError):
            guest("move_card",**change)
        self.owner("board_grant",team=team,uid=uid,access="move")
        guest("move_card",**change)
        self.assertEqual(guest("board",uid=uid)["tasks"][0]["status"],"doing")
        with self.assertRaises(ValueError):
            guest("move_card",**change)
        def act(action,**kwargs):
            return projects.action(dict(project=project,action=action,**kwargs))
        act("save_workflow",revision=0,rules={"done":{"approval":True}})
        move=dict(change,revision=2,status="done")
        guest("move_card",**move)
        guest("move_card",**move)
        pending,=act("load")["approvals"]
        self.assertEqual(guest("board",uid=uid)["tasks"][0]["status"],"doing")
        with self.assertRaises(ValueError):
            guest("review_transition",request=pending["id"],decision="approve")
        act("review_transition",request=pending["id"],decision="reject")
        self.assertFalse(act("load")["approvals"])
        guest("move_card",**move)
        pending,=act("load")["approvals"]
        act("review_transition",request=pending["id"],decision="approve")
        self.assertEqual(guest("board",uid=uid)["tasks"][0]["status"],"done")
        with self.assertRaises(ValueError):
            act("review_transition",request=pending["id"],decision="approve")
        self.owner("member",user=member,role="viewer")
        self.assertFalse(guest("board",uid=uid)["move"])
        projects.action(dict(action="delete_project",project=project))
        projects.action(dict(action="create",name="Other"))
        self.assertEqual(guest("boards"),[])

    def test_directory_scope(self):
        guest=self.guest("admin")
        with self.assertRaises(ValueError):
            guest("directory")
        foreign=self.owner("create",title="Elsewhere")["id"]
        self.invite("editor")
        entry=self.owner("directory")["invitations"][0]
        with self.assertRaises(ValueError):
            self.store.action(dict(action="cancel_invite",id=entry["id"],room=foreign),True)
        self.owner("cancel_invite",id=entry["id"])
        self.owner("space_policy",allow_invites=True,allow_workspace=False,lifetime=1,member_limit=2)
        with self.assertRaises(ValueError):
            self.owner("invite",scope="workspace",role="viewer")
        user=self.guest("editor")
        with self.store.db.transaction() as db:
            db.execute("UPDATE members SET expires=1 WHERE expires IS NOT NULL")
        with self.assertRaises(ValueError):
            user("history")
        self.owner("end_sessions",id="all")
        with self.assertRaises(ValueError):
            guest("history")

    def test_hold_permissions_and_expiry(self):
        author = self.guest("editor")
        policy = dict(hold=True, announcements=True, locked=True, days=1, description="Updates")
        with self.assertRaises(ValueError):
            author("set_policy", **policy)
        msg = author("send", body="Archive", nonce="keep")
        self.owner("set_policy", **policy)
        with self.assertRaises(ValueError):
            self.owner("delete_message", **msg, revision=1)
        with self.assertRaises(ValueError):
            author("send", body="No", nonce="blocked")
        with self.assertRaises(ValueError):
            author("call_join", peer="blocked")
        with self.store.db.transaction() as db:
            db.execute("UPDATE messages SET sent=0")
        self.store.maintain()
        self.assertEqual(self.owner("history")[0]["body"], "Archive")
        policy["hold"] = False
        self.owner("set_policy", **policy)
        self.store.maintain()
        self.assertFalse(self.owner("history")[0]["body"])

    def test_scheduled_permission_recheck(self):
        import time
        author = self.guest("editor")
        author("schedule_post", body="secret", nonce="k", due=int(time.time())+100)
        self.owner("member", user=author("state")["user"], role="viewer")
        with self.store.db.transaction() as db:
            db.execute("UPDATE scheduled_posts SET due=0")
        self.store.maintain()
        self.assertFalse(self.owner("history"))

    def test_poll_privacy_and_attachment(self):
        author = self.guest("editor")
        other = self.guest("commenter")
        key = author("poll", choices=["A","B"], body="Plan", nonce="p")
        author("vote", **key, choice=1)
        other("vote", **key, choice=0)
        other("mark", **key, revision=1, mark="save", enabled=True)
        self.assertFalse(author("history",query="is:saved"))
        self.assertEqual(other("history",query="is:saved")[0]["poll"]["counts"], [1,1])
        with self.assertRaises(ValueError):
            other("close_poll", **key)
        author("close_poll", **key)
        with self.assertRaises(ValueError):
            author("vote", **key, choice=0)
        item = author("post_file", body="Doc", name="doc.txt", nonce="d", content="YWJj")
        self.assertEqual(other("fetch_post_file", **item)["content"],"YWJj")
        author("delete_message", **item, revision=1)
        with self.assertRaises(ValueError):
            other("fetch_post_file", **item)

    def test_meeting_conflicts_and_attendance(self):
        import time
        params=dict(title="Review", starts=int(time.time())+3600, minutes=30, interval=7, count=2)
        self.owner("schedule", **params)
        with self.assertRaises(ValueError):
            self.owner("schedule", **params)
        guest=self.guest("viewer")
        self.assertEqual(len(guest("agenda")),2)
        guest("call_join", peer="guest")
        self.owner("remove_peer",peer="guest")
        with self.assertRaises(ValueError):
            guest("call_poll",peer="guest")
        with self.assertRaises(ValueError):
            guest("attendance")
        self.assertEqual(self.owner("attendance")[0]["reason"], "removed")

    @unittest.skipUnless(os.getenv("HIGHHX_ROOM_BROWSER"), "opt-in Chrome integration")
    def test_browser(self):
        from playwright.sync_api import sync_playwright
        import json
        assets = Path(__file__).resolve().parents[1]/"highhxapp/frontend"
        def dispatch(route):
            req = route.request
            path = req.url.split("/")[-1]
            if path == "room":
                result = self.store.action(req.post_data_json, token=req.headers.get("authorization","")[7:])
                return route.fulfill(body=json.dumps(result),content_type="application/json")
            name = {"":"client.html","room.js":"client.js","room.css":"client.css","room-entry.js":"entry.js"}.get(path)
            if name:
                return route.fulfill(path=assets/("collaboration_"+name))
            route.abort()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", args=["--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream"])
            pages = []
            for name in ("Ann","=Lee","Jo"):
                page = browser.new_page()
                page.set_default_timeout(12000)
                page.route("http://127.0.0.1:8765/**",dispatch)
                if name=="Ann":
                    page.goto("http://127.0.0.1:8765/#"+self.invite("admin"))
                else:
                    invite=self.owner("invite",role="editor",password="guest test password")
                    page.goto("http://127.0.0.1:8765/")
                    page.locator("[name=invitation]").fill(invite["meetingCode"])
                    page.locator("[name=password]").fill("guest test password")
                page.locator('[name=name]').fill(name)
                page.locator("#join button").click()
                page.get_by_text("Join video call",exact=True).click()
                pages.append(page)
            pages[0].get_by_label("Message",exact=True).fill("Review release")
            pages[0].get_by_text("Send",exact=True).click()
            pages[1].get_by_text("Review release",exact=True).wait_for()
            pages[1].once("dialog",lambda d:d.accept("private test report"))
            pages[1].locator("[data-feed]").get_by_text("Report",exact=True).click()
            pages[1].get_by_text("Private report sent",exact=False).wait_for()
            self.assertEqual(self.owner("reports")[0]["reason"],"private test report")
            pages[1].once("dialog",lambda d:d.accept())
            pages[1].get_by_text("Block sender",exact=True).click()
            pages[1].get_by_text("Review release",exact=True).wait_for(state="hidden")
            pages[1].get_by_text("Notifications and privacy",exact=True).click()
            pages[1].get_by_text("Unblock Ann",exact=False).click()
            pages[1].get_by_text("Review release",exact=True).wait_for()
            for page in pages:
                page.wait_for_function("""()=>Array.from(document.querySelectorAll('figure video')).filter(v=>v.videoWidth>0).length>=2""")
            presenter, controller, observer = pages
            presenter.get_by_text("Presentation settings", exact=True).click()
            presenter.get_by_label("Annotate presentation").check()
            presenter.get_by_text("Share screen", exact=True).click()
            grant = presenter.locator("figure").filter(has_text="=Lee").get_by_text(
                "Allow presentation control for 2 minutes", exact=True)
            grant.wait_for()
            presenter.once("dialog", lambda dialog: dialog.accept())
            grant.click()
            zoom = controller.get_by_role("button", name="Zoom in", exact=True)
            zoom.click()
            self.assertEqual(observer.get_by_role("button",name="Zoom in",exact=True).count(), 0)
            presenter.get_by_text("Revoke presentation control", exact=True).click()
            zoom.wait_for(state="hidden")
            presenter.get_by_text("Stop sharing", exact=True).click()
            for mode in ("audio","video"):
                if mode=="video":
                    pages[0].get_by_label("Include microphone activity").check()
                pages[0].get_by_text("Request "+mode+" recording",exact=True).click()
                for participant in pages[1:]:
                    participant.get_by_text("Allow recording and speaker labels" if mode=="video" else "Allow recording",exact=True).click()
                pages[0].get_by_text("● Recording",exact=False).wait_for()
                pages[0].wait_for_timeout(1400)
                with pages[0].expect_download() as media:
                    pages[1].get_by_text("Stop recording",exact=True).click()
                path=media.value.path()
                self.assertGreater(path.stat().st_size,1000)
                if mode=="video":
                    import hashlib,json
                    with pages[0].expect_download() as timeline:
                        pages[0].get_by_text("Save speaker timeline",exact=True).click()
                    side=json.loads(timeline.value.path().read_text())
                    self.assertEqual(side["digest"],hashlib.sha256(path.read_bytes()).hexdigest())
                    self.assertEqual({span[0] for span in side["spans"]},{0,1,2})
                import subprocess,imageio_ffmpeg
                result=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-i",str(path),"-f","null","-"],
                                      capture_output=True,timeout=15,check=True)
                self.assertIn(b"Audio:",result.stderr)
                self.assertEqual(b"Video:" in result.stderr,mode=="video")
            pages[0].get_by_text("Meeting calendar",exact=True).click()
            pages[0].get_by_text("Show room attendance",exact=True).click()
            with pages[0].expect_download() as download:
                pages[0].get_by_text("Export visits as CSV",exact=True).click()
            import csv
            with download.value.path().open(newline="") as stream:
                visits=list(csv.DictReader(stream))
            self.assertEqual({v["Participant"] for v in visits},{"Ann","'=Lee","Jo"})
            browser.close()

    @unittest.skipUnless(os.getenv("HIGHHX_ROOM_BROWSER") and importlib.util.find_spec("webauthn"),"Chrome and identity extra")
    def test_passkey_browser(self):
        from playwright.sync_api import sync_playwright
        import json
        origin="https://rooms.example.test"
        assets=Path(__file__).resolve().parents[1]/"highhxapp/frontend"
        def dispatch(route):
            req=route.request
            path=req.url.split("/")[-1]
            if path=="room":
                try:
                    result=self.store.action(req.post_data_json, token=req.headers.get("authorization","")[7:],origin=origin)
                except ValueError as error:
                    return route.fulfill(status=400,json={"error":str(error)})
                return route.fulfill(json=result)
            name={"":"client.html","room.js":"client.js","room.css":"client.css","room-entry.js":"entry.js"}.get(path)
            if name:
                return route.fulfill(path=assets/("collaboration_"+name))
            route.abort()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="chrome")
            page=browser.new_page()
            page.set_default_timeout(8000)
            cdp=page.context.new_cdp_session(page)
            cdp.send("WebAuthn.enable")
            cdp.send("WebAuthn.addVirtualAuthenticator",{"options":{"protocol":"ctap2","transport":"internal",
                     "hasResidentKey":True,"hasUserVerification":True,"isUserVerified":True,
                     "automaticPresenceSimulation":True}})
            page.route(origin+"/**",dispatch)
            page.goto(origin+"/#"+self.invite("editor"))
            page.locator('[name=name]').fill("Casey")
            page.locator("#join button").click()
            page.get_by_text("Register passkey",exact=True).click()
            page.get_by_text("Passkey registered for this membership.",exact=True).wait_for()
            original=json.loads(page.evaluate("sessionStorage.getItem('highhx-remote-room')"))
            page.locator("#leave").click()
            page.get_by_text("Sign in with passkey",exact=True).click()
            page.get_by_label("Message",exact=True).wait_for()
            current=json.loads(page.evaluate("sessionStorage.getItem('highhx-remote-room')"))
            self.assertEqual(current["user"],original["user"])
            self.assertNotEqual(current["token"],original["token"])
            self.owner("package_passkey",previous=False,enabled=True)
            operation=dict(action="package_register",room=self.room,label="Work device")
            device=self.store.action(operation,token=current["token"])
            self.assertTrue(device["id"])
            with self.store.db.transaction() as db:
                db.execute("UPDATE room_devices SET issued=0 WHERE member=?",(current["user"],))
            with self.assertRaisesRegex(ValueError,"past hour"):
                self.store.action(operation,token=current["token"])
            self.owner("member",user=current["user"],role="revoke")
            with self.assertRaises(ValueError):
                self.store.action(dict(action="history",room=self.room),token=current["token"])
            browser.close()
