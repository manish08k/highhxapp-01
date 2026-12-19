"""Shared rooms, durable CRDT history, presence, and backend authorization."""

from base64 import b64encode
from hashlib import sha256
import secrets
import sqlite3
from threading import Event, Thread
from time import time, monotonic
from uuid import uuid4

from highhxapp.collaboration_crdt import CollaborativeText
from .room_services import SCHEDULE_RECOVERY, POST_LIMITS, EXTRAS, post_extra, OUTBOX, outbox, deliver, MEETINGS, meetings, call_event, Calls, MIGRATION, messages, GOVERNANCE, policy_for, change_policy
from .project_store import ProjectStore
from . import room_partners, connect_alerts, room_workflows, room_whiteboard, chat_transfers, project_channels, room_resources, room_emoji, room_direct, meeting_audience, meeting_events, recording_shares, speaker_activity, meeting_transcription, room_reports, recording_library, meeting_links, recording, breakouts, room_admin, team_access, meet_access, room_inbox, meet_sfu, room_identity, room_oidc, scim, team_packages
from highhxapp.local_database import LocalDatabase
from highhxapp.storage import NOTE_WRITES, note_path, split_meta, join_meta, write_atomic, snapshot

from . import note_publications, room_canvas, package_devices, presenter_output, document_controls

SCHEMA=((
    "CREATE TABLE rooms (id TEXT PRIMARY KEY, title TEXT NOT NULL, path TEXT NOT NULL, file_digest TEXT NOT NULL, head INTEGER NOT NULL, markdown TEXT NOT NULL)",
    "CREATE TABLE revisions (room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, number INTEGER NOT NULL, state BLOB NOT NULL, PRIMARY KEY(room,number))",
    "CREATE TABLE members (id TEXT PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, name TEXT NOT NULL, role TEXT NOT NULL, token TEXT UNIQUE NOT NULL, cursor INTEGER NOT NULL DEFAULT 0, selection INTEGER NOT NULL DEFAULT 0, seen REAL NOT NULL DEFAULT 0)",
    "CREATE TABLE invitations (key TEXT PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, role TEXT NOT NULL, expiry INTEGER NOT NULL)",
    "CREATE TABLE mutations (room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, actor TEXT NOT NULL, key TEXT NOT NULL, time REAL NOT NULL, PRIMARY KEY(room,actor,key))",
    "CREATE TABLE comments (id INTEGER PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, actor TEXT NOT NULL, body TEXT NOT NULL, position INTEGER NOT NULL, time REAL NOT NULL)",
    "CREATE TABLE reviews (id INTEGER PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, actor TEXT NOT NULL, revision INTEGER NOT NULL, decision TEXT NOT NULL, body TEXT NOT NULL, time REAL NOT NULL)",
    "CREATE TABLE activity (id INTEGER PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, actor TEXT NOT NULL, action TEXT NOT NULL, time REAL NOT NULL)",
),(
    "CREATE TABLE spaces (id TEXT PRIMARY KEY, title TEXT NOT NULL)",
    "ALTER TABLE rooms ADD COLUMN space TEXT REFERENCES spaces(id)",
    "INSERT INTO spaces SELECT id,title FROM rooms",
    "UPDATE rooms SET space=id WHERE space IS NULL",
    "ALTER TABLE invitations ADD COLUMN scope TEXT NOT NULL DEFAULT 'room'",
    "ALTER TABLE members ADD COLUMN scope TEXT NOT NULL DEFAULT 'room'",
    "ALTER TABLE members ADD COLUMN active_room TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX rooms_space ON rooms(space,title)",
),(
    "CREATE TABLE room_files (id TEXT PRIMARY KEY, room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, name TEXT NOT NULL, body BLOB NOT NULL)",
    "CREATE INDEX room_files_room ON room_files(room,name)",
), MIGRATION, GOVERNANCE, MEETINGS, OUTBOX, EXTRAS, room_admin.SCHEMA, team_access.SCHEMA, meet_access.SCHEMA, room_inbox.SCHEMA, meet_sfu.SCHEMA, room_identity.SCHEMA, room_oidc.SCHEMA, scim.SCHEMA, team_packages.SCHEMA, meet_sfu.DISCONNECTS, meet_sfu.DEVICE_SCOPE, meet_sfu.ATTENDANCE, meet_sfu.SCREEN_POLICY, breakouts.SCHEMA, meeting_links.SCHEMA, room_inbox.SCHEDULE, recording_library.SCHEMA, room_identity.DEVICE_ADMIN, recording.POLICY, room_reports.SCHEMA, room_inbox.BLOCKS, POST_LIMITS, meeting_transcription.SCHEMA, recording_library.CHAPTERS, speaker_activity.SCHEMA, recording_shares.SCHEMA, meeting_events.SCHEMA, meeting_audience.SCHEMA, room_direct.SCHEMA, (
    "ALTER TABLE rooms ADD COLUMN private_channel INTEGER NOT NULL DEFAULT 0 CHECK(private_channel IN (0,1))",
    "ALTER TABLE rooms ADD COLUMN category TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX room_channels ON rooms(space,private_channel,category,title)",
),room_emoji.SCHEMA, room_resources.SCHEMA, project_channels.SCHEMA, (
    "ALTER TABLE rooms ADD COLUMN description_version INTEGER NOT NULL DEFAULT 0",
), SCHEDULE_RECOVERY, chat_transfers.SCHEMA, room_whiteboard.SCHEMA, (
    "CREATE TABLE personal_meeting(singleton INTEGER PRIMARY KEY CHECK(singleton=1), room TEXT UNIQUE NOT NULL REFERENCES rooms(id) ON DELETE CASCADE)",
    "ALTER TABLE invitations ADD COLUMN remaining INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE invitations ADD COLUMN temporary INTEGER NOT NULL DEFAULT 0",
), (
    "ALTER TABLE rooms ADD COLUMN delegate_hosts INTEGER NOT NULL DEFAULT 0",
), (
    """CREATE TABLE meeting_access_log(id INTEGER PRIMARY KEY AUTOINCREMENT,
       room TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,created REAL NOT NULL,
       member TEXT NOT NULL,name TEXT NOT NULL,role TEXT NOT NULL,event TEXT NOT NULL,subject TEXT NOT NULL)""",
    "CREATE INDEX meeting_log_page ON meeting_access_log(room,id)",
    "CREATE INDEX meeting_log_expiry ON meeting_access_log(room,created)",
),room_workflows.SCHEMA,note_publications.SCHEMA,room_canvas.SCHEMA,team_packages.LINK_SCHEMA,package_devices.SCHEMA,presenter_output.SCHEMA,("ALTER TABLE rooms ADD COLUMN encrypted_media INTEGER NOT NULL DEFAULT 0",),document_controls.SCHEMA,connect_alerts.SCHEMA,room_partners.SCHEMA,package_devices.PASSKEY_SCHEMA)
ROLES={"admin","editor","commenter","viewer"}
EDITORS={"owner","admin","editor"}
COMMENTERS=EDITORS|{"commenter"}
ADMINS={"owner","admin"}


def digest(token):
    return sha256(token.encode()).hexdigest()


def short(value, length, label, allow_empty=False):
    if not isinstance(value,str) or len(value)>length or (not allow_empty and not value.strip()):
        raise ValueError("Invalid "+label+".")
    return value.strip()


class CollaborationStore:
    def __init__(self, root):
        self.db=LocalDatabase(root/".highhx-collaboration.sqlite3",SCHEMA)
        self.crdt=CollaborativeText()
        self.calls = Calls()
        self.passkeys=room_identity.Passkeys()
        self.oidc=room_oidc.Login()
        self.typing={}
        self.preview_times={}
        self.root = root
        self.stop = Event()
        self.worker = None

    def maintain(self):
        if not self.db.path.exists():
            return
        with NOTE_WRITES, self.db.transaction() as db:
            now=time()
            db.execute("DELETE FROM package_links WHERE expires<=?",(now,))
            db.execute("DELETE FROM package_devices WHERE expires<=?",(now,))
            db.execute("DELETE FROM note_publications WHERE expires<=?",(now,))
            db.execute("DELETE FROM recording_grants WHERE until<=?",(now,))
            db.execute("DELETE FROM speaker_consent WHERE created<?",(now-30*86400,))
            db.execute("DELETE FROM abuse_reports WHERE resolved<?",(now-90*86400,))
            db.execute("DELETE FROM sfu_events WHERE received<?",(now-90000,))
            db.execute("DELETE FROM sfu_tickets WHERE issued<? AND identity NOT IN (SELECT identity FROM sfu_grants)",(now-90000,))
            db.execute("DELETE FROM room_devices WHERE expires<=?",(now,))
            for member in db.execute("SELECT id FROM members WHERE expires<=?",(now,)).fetchall():
                room_admin.revoke(db,self.calls,member["id"])
            db.execute("DELETE FROM chat_uploads WHERE expires<=?",(now,))
            db.execute("DELETE FROM post_receipts WHERE processed<?",(now-30*86400,))
            due=db.execute("SELECT DISTINCT room FROM scheduled_posts WHERE due<=? AND retry_after<=?",(now,now)).fetchall()
            for row in due:
                deliver(db,row["room"])
            for row in db.execute("SELECT room,days FROM room_policy WHERE hold=0 AND days>0"):
                self.expire(db,row["room"],row["days"])
            room_workflows.advance(db,now,self)
        recording_library.cleanup(self)
        meet_sfu.drain(self.db,now)

    @staticmethod
    def expire(db,room,days):
        cutoff=time()-86400*days
        db.execute("DELETE FROM meeting_access_log WHERE room=? AND created<?",(room,cutoff))
        db.execute("DELETE FROM board_strokes WHERE room=? AND created<?",(room,cutoff))
        db.execute("DELETE FROM room_canvas WHERE room=? AND updated<?",(room,cutoff))
        db.execute("DELETE FROM audience_items WHERE room=? AND created<?",(room,cutoff))
        db.execute("DELETE FROM direct_posts WHERE thread IN (SELECT id FROM direct_threads WHERE room=?) AND sent<?",(room,cutoff))
        for table in ("message_marks","polls","post_files"):
            db.execute(f"DELETE FROM {table} WHERE message IN (SELECT id FROM messages WHERE room=? AND sent<? AND body!='')",(room,cutoff))
        db.execute("UPDATE messages SET body='',fingerprint='',pinned=0,revision=revision+1 WHERE room=? AND sent<? AND body!=''",(room,cutoff))

    def start(self, report):
        if self.worker and self.worker.is_alive():
            return
        self.stop.clear()
        def loop():
            while not self.stop.is_set():
                try:
                    self.maintain()
                except (sqlite3.Error,OSError,ValueError) as exc:
                    report(type(exc).__name__)
                self.stop.wait(10)
        self.worker=Thread(target=loop,daemon=True,name="room-maintenance")
        self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(timeout=3)

    def create(self, db, data, remote=False):
        title=short(data["title"],150,"room title")
        path="" if remote else data.get("path","")
        body,file_digest=("" if remote else data.get("body", "")), ""
        if path:
            file=note_path(path)
            if file.stat().st_size>600000:raise ValueError("The selected note exceeds the shared document limit.")
            original=file.read_text(encoding="utf-8")
            body,_=split_meta(original)
            file_digest=digest(original)
        category=short(data.get("category",""),60,"channel category",True)
        visibility=data.get("visibility","workspace")
        if visibility not in ("workspace","private") or (category and not category.isprintable()):
            raise ValueError("Invalid channel settings.")
        mode=data.get("posting","members")
        if mode not in ("members","announcements"):
            raise ValueError("Choose a channel posting policy.")
        state=self.crdt.initial(body)
        room=uuid4().hex
        space=data.get("space")
        if space:
            if not db.execute("SELECT 1 FROM spaces WHERE id=?",(space,)).fetchone():
                raise ValueError("This shared workspace is unavailable.")
        else:
            space=uuid4().hex
            label=short(data.get("workspace") or title,150,"workspace name")
            db.execute("INSERT INTO spaces VALUES (?,?)",(space,label))
        db.execute("INSERT INTO rooms (id,title,path,file_digest,head,markdown,space) VALUES (?,?,?,?,1,?,?)",
                   (room,title,path,file_digest,body,space))
        db.execute("UPDATE rooms SET private_channel=?,category=? WHERE id=?",(visibility=="private",category,room))
        if mode=="announcements":
            change_policy(db,room,dict(days=0,hold=False,announcements=True,locked=False,description=""))
        db.execute("INSERT INTO revisions VALUES (?,1,?)",(room,state))
        if not remote:
            for name, body in data.get("attachments", []):
                db.execute("INSERT INTO room_files VALUES (?,?,?,?)", (uuid4().hex, room, name, body))
        self.log(db,room,"Workspace owner","created room")
        return {"id":room,"title":title,"space":space}

    @staticmethod
    def log(db,room,actor,action):
        db.execute("INSERT INTO activity(room,actor,action,time) VALUES (?,?,?,?)",(room,actor,action,time()))

    def enter(self,db,data):
        invitation=short(data["invitation"],120,"invitation")
        invitation_key=meeting_links.resolve(db,invitation,data.get("password",""))
        row=db.execute("SELECT room,role,expiry,scope,remaining,temporary,partner FROM invitations WHERE key=?",(invitation_key,)).fetchone()
        if not row or row["expiry"]<=time():
            raise ValueError("This invitation is invalid, expired, or already used.")
        space=db.execute("SELECT space FROM rooms WHERE id=?",(row["room"],)).fetchone()[0]
        policy=room_admin.access(db,space)
        if not policy["allow_invites"] or row["scope"]=="workspace" and not policy["allow_workspace"]:
            raise ValueError("Guest access is restricted.")
        if db.execute("SELECT count(*) FROM members m JOIN rooms r ON r.id=m.room WHERE r.space=?",(space,)).fetchone()[0]>=policy["member_limit"]:
            raise ValueError("Workspace guest limit reached.")
        name=short(data["name"],80,"display name")
        if row["partner"]:
            name=short(name,77-len(row["partner"]),"external display name")
            if not name.isprintable():
                raise ValueError("Choose a printable display name.")
            name="["+row["partner"]+"] "+name
        if db.execute("SELECT COUNT(*) FROM members WHERE room=?",(row["room"],)).fetchone()[0]>=60:
            raise ValueError("This room has reached its member limit.")
        key=secrets.token_urlsafe(32)
        user=uuid4().hex
        db.execute("INSERT INTO members(id,room,name,role,token,scope,partner) VALUES (?,?,?,?,?,?,?)",(user,row["room"],name,row["role"],digest(key),row["scope"],row["partner"]))
        now=time()
        expiry=now+3600*policy["lifetime"] if db.execute("SELECT 1 FROM space_access WHERE space=?",(space,)).fetchone() else None
        if row["temporary"]:
            expiry=min(expiry or row["expiry"],row["expiry"])
        db.execute("UPDATE members SET joined=?,expires=? WHERE id=?",(now,expiry,user))
        if row["remaining"]==1:
            db.execute("DELETE FROM invitations WHERE key=?",(invitation_key,))
        else:
            db.execute("UPDATE invitations SET remaining=remaining-1 WHERE key=?",(invitation_key,))
        self.log(db,row["room"],name,"joined as "+row["role"])
        return {"room":row["room"],"token":key,"name":name,"role":row["role"],"user":user}

    @staticmethod
    def identity(db,room,owner,token):
        if owner:return {"role":"owner","name":"Workspace owner","id":"owner","scope":"workspace"}
        if not isinstance(token,str) or not 32<=len(token)<=120:
            raise ValueError("Join this collaboration room first.")
        row=db.execute("SELECT m.id,m.name,m.role,m.scope FROM members m JOIN rooms course ON course.id=m.room "
                       "JOIN rooms target ON target.id=? WHERE NOT EXISTS "
                       "(SELECT 1 FROM provisioned_users WHERE member=m.id AND active=0) AND (m.token=? OR m.id IN "
                       "(SELECT member FROM room_devices WHERE token=? AND expires>?)) AND (m.expires IS NULL OR m.expires>?) AND "
                       "(m.room=target.id OR (m.scope='workspace' AND course.space=target.space AND target.private_channel=0))",(room,digest(token),digest(token),time(),time())).fetchone()
        if not row:raise ValueError("This collaboration session is unavailable or was revoked.")
        return dict(row)

    def state(self,db,room,actor,data):
        position=data.get("cursor")
        if type(position) is int and actor["id"]!="owner":
            selected=data.get("selection",position)
            db.execute("UPDATE members SET cursor=?,selection=?,seen=?,active_room=? WHERE id=?",
                       (min(len(room["markdown"]),max(0,position)),min(len(room["markdown"]),max(0,selected)) if type(selected) is int else 0,time(),room["id"],actor["id"]))
        elif actor["id"]!="owner":
            db.execute("UPDATE members SET seen=?,active_room=? WHERE id=?",(time(),room["id"],actor["id"]))
        active=[dict(item) for item in db.execute("SELECT id,name,role,cursor,selection FROM members WHERE active_room=? AND seen>? ORDER BY name",
                                                (room["id"],time()-8))]
        data_out={"id":room["id"],"title":room["title"],"head":room["head"],"role":actor["role"],"user":actor["id"],
                  "presence":active,"scope":actor["scope"],"space":room["space"],
                  "comments":[dict(row) for row in db.execute("SELECT * FROM comments WHERE room=? ORDER BY id DESC LIMIT 100",(room["id"],))],
                  "reviews":[dict(row) for row in db.execute("SELECT * FROM reviews WHERE room=? ORDER BY id DESC LIMIT 100",(room["id"],))],
                  "activity":[dict(row) for row in db.execute("SELECT actor,action,time FROM activity WHERE room=? ORDER BY id DESC LIMIT 80",(room["id"],))]}
        data_out["cohost"]=actor["role"]=="admin" and bool(room["delegate_hosts"])
        data_out["documentAccess"]=room["document_access"]
        data_out["privateChannel"]=bool(room["private_channel"])
        data_out["category"]=room["category"]
        data_out["description"]=policy_for(db,room["id"])["description"]
        data_out["descriptionVersion"]=room["description_version"]
        data_out["seat"]=breakouts.seat(db,room["id"],actor["id"])
        data_out["files"] = [dict(item) for item in db.execute(
            "SELECT id,name,length(body) AS size FROM room_files WHERE room=? ORDER BY name", (room["id"],))]
        if data.get("after")!=room["head"]:data_out["markdown"]=room["markdown"]
        if actor["role"] in ADMINS:
            data_out["members"]=[dict(row) for row in db.execute(
                "SELECT m.id,m.name,m.role,m.scope,m.partner FROM members m JOIN rooms source ON source.id=m.room "
                "WHERE (m.room=? AND m.scope='room') OR (m.scope='workspace' AND source.space=? AND ?='workspace') ORDER BY name",
                (room["id"],room["space"],"room" if room["private_channel"] else actor["scope"]))]
        if actor["role"]=="owner":
            data_out["source"]=room["path"]
            data_out["partners"]=room_partners.directory(db,room["id"])
        return data_out

    def edit(self,db,room,actor,data):
        if not document_controls.editable(actor["role"],room["document_access"]):
            raise ValueError("Your room role cannot edit this document.")
        key=short(data["key"],80,"edit identifier")
        fields=(room["id"],actor["id"],key)
        if db.execute("SELECT 1 FROM mutations WHERE room=? AND actor=? AND key=?",fields).fetchone():
            return self.state(db,room,actor,{})
        base=data.get("base")
        if type(base) is not int or base>room["head"]:
            raise ValueError("Edit base revision is invalid.")
        prior=db.execute("SELECT state FROM revisions WHERE room=? AND number=?",(room["id"],base)).fetchone()
        if not prior:raise ValueError("This offline base expired. Keep a copy of your draft, then reopen the room.")
        head=db.execute("SELECT state FROM revisions WHERE room=? AND number=?",(room["id"],room["head"])).fetchone()
        state,markdown=self.crdt.merge(prior["state"],head["state"],data["markdown"])
        db.execute("INSERT INTO mutations VALUES (?,?,?,?)",(*fields,time()))
        if state!=head["state"]:
            number=room["head"]+1
            db.execute("INSERT INTO revisions VALUES (?,?,?)",(room["id"],number,state))
            document_controls.record(db,room["id"],number,actor["name"])
            db.execute("UPDATE rooms SET head=?,markdown=? WHERE id=?",(number,markdown,room["id"]))
            db.execute("DELETE FROM revisions WHERE room=? AND number<?",(room["id"],number-96))
            db.execute("DELETE FROM mutations WHERE room=? AND time<?",(room["id"],time()-30*86400))
            if base!=room["head"]:self.log(db,room["id"],actor["name"],"merged concurrent edits")
            room={**dict(room),"head":number,"markdown":markdown}
        return self.state(db,room,actor,{})

    def incoming_message(self,token,payload):
        with NOTE_WRITES,self.db.transaction() as db:
            return room_workflows.incoming(db,token,payload)

    def action(self, data, owner=False, token="", *, origin=""):
        action=data.get("action")
        if action=="presenter_output" and owner:
            return presenter_output.action(self,data)
        if action=="preview_message_link":
            from .web_reader import preview
            import re
            key=short(data.get("room"),40,"room identifier")
            message=data.get("id")
            url=short(data.get("url"),4096,"web link")
            if type(message)!=int or not 0<message<2**63:
                raise ValueError("Invalid message.")
            def authorize(db):
                actor=self.identity(db,key,owner,token)
                policy=policy_for(db,key)
                row=db.execute("""SELECT body,sent FROM messages WHERE room=? AND id=? AND NOT EXISTS(
                    SELECT 1 FROM message_blocks WHERE room=? AND viewer=? AND subject=messages.author)""",
                    (key,message,key,actor["id"])).fetchone()
                if (not row or (policy["days"] and not policy["hold"] and row["sent"]<time()-policy["days"]*86400)
                        or url not in [link.rstrip(".,;:!?)") for link in re.findall(r'https?://[^\s<>"\x27]+',row["body"])[:5]]):
                    raise ValueError("This message link is unavailable.")
                return actor["id"]
            with NOTE_WRITES,self.db.transaction() as db:
                uid=authorize(db)
                now=time()
                self.preview_times={k:v for k,v in self.preview_times.items() if now-v<2}
                if uid in self.preview_times:raise ValueError("Wait two seconds between previews.")
                self.preview_times[uid]=now
            result=preview(url)
            with NOTE_WRITES,self.db.transaction() as db:
                authorize(db)
            return result
        if not owner and action in ("oidc_begin","oidc_finish"):
            result=self.oidc.exchange(origin,data)
            if action=="oidc_begin":
                return result
            with self.db.transaction() as db:
                return room_oidc.complete(db,result)
        with NOTE_WRITES, self.db.transaction() as db:
            if action=="list" and owner:
                return [dict(row) for row in db.execute("SELECT rooms.id,rooms.title,rooms.head,path,space,spaces.title AS workspace,rooms.category,rooms.private_channel,coalesce((SELECT announcements FROM room_policy WHERE room=rooms.id),0) announcements FROM rooms JOIN spaces ON rooms.space=spaces.id ORDER BY spaces.title,rooms.title LIMIT 300")]
            if owner and action=="personal_meeting":
                saved=db.execute("SELECT id,title,space FROM personal_meeting JOIN rooms ON rooms.id=personal_meeting.room").fetchone()
                if saved:
                    return dict(saved)
                result=self.create(db,dict(title="Personal meeting room",visibility="private",category="Meetings"))
                change_policy(db,result["id"],dict(days=0,hold=False,announcements=False,locked=False,description="Personal meeting room",waiting=True))
                db.execute("INSERT INTO personal_meeting VALUES (1,?)",(result["id"],))
                return result
            if owner and action=="project_channel":
                return project_channels.open_channel(self,db,data)
            if action=="create" and owner:return self.create(db,data)
            if not owner and action in ("passkey_begin","passkey_finish"):
                return self.passkeys.handle(db,origin,data)
            if action=="join" and not owner:return self.enter(db,data)
            key=short(data.get("room"),40,"room identifier")
            actor=self.identity(db,key,owner,token)
            room=db.execute("SELECT * FROM rooms WHERE id=?",(key,)).fetchone()
            if not room:raise ValueError("This collaboration room is unavailable.")
            role,name=actor["role"],actor["name"]
            actor=dict(actor,cohost=role=="admin" and bool(room["delegate_hosts"]))
            def access_event(event,subject=""):
                db.execute("""INSERT INTO meeting_access_log(room,created,member,name,role,event,subject)
                              VALUES(?,?,?,?,?,?,?)""",(key,time(),actor["id"],name,role,event,subject))
            if action=="meeting_log":
                if not owner:
                    raise ValueError("The meeting access log is restricted to the room owner.")
                before=data.get("before",2**63-1)
                if type(before) is not int or not 0<before<2**63:
                    raise ValueError("Invalid meeting log cursor.")
                retention=policy_for(db,key)
                if retention["days"] and not retention["hold"]:
                    self.expire(db,key,retention["days"])
                page=db.execute("""SELECT id,created,member,name,role,event,subject FROM meeting_access_log
                                   WHERE room=? AND id<? ORDER BY id DESC LIMIT 201""",(key,before)).fetchall()
                return {"events":[dict(row) for row in page[:200]],"before":page[199]["id"] if len(page)>200 else None}
            if not owner and action in ("register_begin","register_finish"):
                if db.execute("SELECT 1 FROM federated_members WHERE member=?",(actor["id"],)).fetchone():
                    raise ValueError("Use the configured organization sign-in.")
                return self.passkeys.handle(db,origin,data,actor)
            if not owner and action=="logout":
                self.calls.logout(digest(token))
                db.execute("UPDATE sfu_grants SET revoked=1,due=0 WHERE device=?",(digest(token),))
                db.execute("DELETE FROM room_devices WHERE token=?",(digest(token),))
                db.execute("UPDATE members SET token=? WHERE token=?",(digest(secrets.token_urlsafe(32)),digest(token)))
                return {"ok":True}
            if action in ("shared_recordings","recording_chunk"):
                return recording_shares.read(self,db,key,actor,data)
            if action=="report_abuse":
                return room_reports.submit(db,self.calls,key,actor,None if owner else digest(token),data)
            if owner and action in ("reports","resolve_report"):
                return room_reports.review(db,key,data)
            if owner and action=="provision_oidc":
                user=room_oidc.provision(db,room,data)
                self.log(db,key,name,"provisioned OIDC member "+user)
                return {"id":user}
            if not owner and room["package_passkey"] and action in team_packages.LINK_ACTIONS+(
                    "package_register","package_read","package_list","package_publish"):
                if not db.execute("""SELECT 1 FROM room_devices WHERE member=? AND token=?
                        AND method='Passkey' AND expires>? AND issued>?""",
                        (actor["id"],digest(token),time(),time()-3600)).fetchone():
                    raise ValueError("Sign in with a passkey in the past hour for Vault transfers.")
            if (owner and action in package_devices.ADMIN) or (not owner and action=="package_register"):
                return package_devices.manage(self,db,room,actor,data)
            if not owner and action in team_packages.LINK_ACTIONS+("package_list","package_read","package_publish"):
                package_devices.check(db,room,actor,data)
            if not owner and action in team_packages.LINK_ACTIONS:
                result=team_packages.link_action(db,room,actor,data)
                self.log(db,key,name,action)
                return result
            if not owner and action in ("package_list","package_read","package_publish"):
                result=team_packages.action(db,room,actor,data)
                if action!="package_list":
                    self.log(db,key,name,action+" "+data["team"]+" revision "+str(result["revision"]))
                return result
            if action in team_access.ACTIONS:
                result=team_access.perform(db,room,actor,data,self.root)
                if isinstance(result,str):
                    self.log(db,key,name,result)
                    return {"ok":True}
                return result
            if owner and action in ("rename_space","directory_role","retention_overview","retention_batch"):
                return room_admin.governance(self,db,room,data)
            if owner and action=="partner_disconnect":
                return room_partners.disconnect(self,db,key,data)
            if owner and action=="audit_page":
                return room_admin.audit_page(db,room["space"],data)
            if owner and action in ("directory","space_policy","cancel_invite","end_sessions","end_device"):
                result=room_admin.admin(db,self.calls,room,data)
                if action=="directory":
                    return dict(result,oidc=room_oidc.enabled())
                self.log(db,key,name,result)
                return {"ok":True}
            if action in ("history","feed","send","scheduled","unschedule","reschedule"):
                deliver(db,key)
            if action in ("schedule_post","scheduled","unschedule","reschedule"):
                return outbox(db,key,actor,data)
            if action in meeting_events.ACTIONS:
                result=meeting_events.perform(db,key,actor,data)
                if action in ("save_template","remove_template","register_event"):
                    self.log(db,key,name,action)
                return result
            if action in ("agenda","schedule","cancel_meeting","attendance"):
                result=meetings(db,key,actor,data)
                if action in ("schedule","cancel_meeting"):
                    self.log(db,key,name,action)
                return result
            if action=="set_policy" and owner:
                if "expectedRetention" in data:
                    previous=policy_for(db,key)
                    if data["expectedRetention"]!=[previous["days"],bool(previous["hold"])]:
                        raise ValueError("Retention changed. Reopen the channel before saving policies.")
                if "delegate_hosts" in data:
                    delegate=data["delegate_hosts"]
                    if type(delegate) is not bool:
                        raise ValueError("Invalid co-host setting.")
                    if delegate!=bool(room["delegate_hosts"]):
                        db.execute("UPDATE rooms SET delegate_hosts=? WHERE id=?",(delegate,key))
                        access_event("co-host delegation enabled" if delegate else "co-host delegation disabled")
                        self.log(db,key,name,"enabled admin co-hosts" if delegate else "disabled admin co-hosts")
                previous=policy_for(db,key)
                if data.get("keepDescription") is True:
                    data=dict(data,description=previous["description"])
                result=change_policy(db,key,data)
                for flag in ("locked","waiting","webinar","restrict_share","record_mode"):
                    if previous[flag]!=result[flag]:
                        access_event(flag+" changed to "+str(result[flag]))
                if previous["description"]!=result["description"]:
                    db.execute("UPDATE rooms SET description_version=description_version+1 WHERE id=?",(key,))
                if previous["record_mode"]!=result["record_mode"]:
                    recording.cancel_room(self.calls,key)
                    self.log(db,key,name,"direct recording permission "+result["record_mode"])
                if any(result[k] and not previous[k] for k in ("webinar","restrict_share")):
                    db.execute("""UPDATE sfu_grants SET revoked=1,due=0 WHERE room=?
                               AND member IN (SELECT id FROM members WHERE role IN ('editor','commenter'))""",(key,))
                self.log(db,key,name,f"updated chat retention to {result['days']} days, hold {result['hold']}, announcements {result['announcements']}, call lock {result['locked']}, share restriction {result['restrict_share']}, posting limits {result['slow_seconds']}/{result['repeat_seconds']} seconds")
                return result
            policy=policy_for(db,key)
            if owner and action=="share_progress":
                return project_channels.configure(self,db,key,data.get("enabled"))
            if action=="resources" and data.get("includeProgress") is True:
                return {"items": room_resources.perform(db,key,actor,data,policy),
                        "project": project_channels.progress(self,db,key,owner)}
            if action in room_resources.ACTIONS:
                return room_resources.perform(db,key,actor,data,policy)
            if action in ("emoji_list","emoji_add","emoji_remove"):
                result=room_emoji.perform(db,key,actor,data,policy)
                if action=="emoji_list":
                    return result
                self.log(db,key,name,action+" "+result)
                return {"ok":True}
            if action in room_direct.ACTIONS:
                return room_direct.perform(db,key,actor,data,policy)
            if action in meeting_audience.ACTIONS:
                return meeting_audience.perform(db,key,actor,data,policy)
            if action=="media_encryption" and owner:
                enabled=data.get("enabled")
                if type(enabled) is not bool or data.get("previous") is not bool(room["encrypted_media"]):
                    raise ValueError("Reload the meeting policy before changing encryption.")
                if db.execute("SELECT 1 FROM sfu_grants WHERE room=?",(key,)).fetchone() or any(
                        peers for channel,peers in self.calls.rooms.items() if channel==key or channel.startswith(key+"-")):
                    raise ValueError("End all calls and wait for admission tickets to expire before changing encryption.")
                if enabled and not meet_sfu.endpoint():
                    raise ValueError("Configure LiveKit before enabling encrypted SFU media.")
                db.execute("UPDATE rooms SET encrypted_media=? WHERE id=?",(enabled,key))
                access_event("SFU end-to-end encryption "+("required" if enabled else "disabled"))
                return {"enabled":enabled}
            if action=="policy":
                return dict(policy,encryptedMedia=bool(room["encrypted_media"]),delegate_hosts=bool(room["delegate_hosts"]),sfu=bool(meet_sfu.connect_sources()))
            if action in ("breakouts","assign_breakouts"):
                result=breakouts.manage(db,self.calls,room,actor,data)
                if action=="assign_breakouts":
                    self.log(db,key,name,"updated breakout assignments")
                return result
            if action in ("call_feedback","recording","sfu_status","sfu_ticket","call_join","call_poll","signal","remove_peer","call_leave"):
                channel=breakouts.seat(db,key,actor["id"])["channel"]
                actor["device"]=digest(token) if not owner else None
            if action=="recording":
                if data.get("decision")=="request" and not recording.permitted(actor,policy):
                    raise ValueError("Recording restricted by room policy.")
                return recording.decide(db,self.calls,key,channel,actor,data)
            if action=="sfu_status":
                identity=short(data.get("identity"),100,"participant")
                origin=meet_sfu.endpoint()
                valid=db.execute("""SELECT 1 FROM sfu_grants WHERE room=? AND identity=?
                        AND origin=? AND member=? AND device IS ? AND revoked=0 AND channel=?""",
                        (key,identity,origin,actor["id"],digest(token) if not owner else None,channel)).fetchone()
                result={"admitted":bool(origin and valid)}
                if valid:
                    result["presenterModes"]=[r[0] for r in db.execute("""SELECT DISTINCT j.mode FROM presenter_jobs j
                        JOIN sfu_grants g ON g.identity=j.identity WHERE j.room=? AND j.channel=?
                        AND g.revoked=0 AND j.state IN ('EGRESS_STARTING','EGRESS_ACTIVE','EGRESS_ENDING')""",(key,channel))]
                return result
            if action=="sfu_remove":
                identity=short(data.get("identity"),100,"participant")
                if not (owner or actor["cohost"]) or not db.execute("""UPDATE sfu_grants SET revoked=1,due=0
                        WHERE room=? AND identity=? AND origin=? AND member!='owner'
                        AND (? OR member IN (SELECT id FROM members WHERE role!='admin'))""",
                        (key,identity,meet_sfu.endpoint(),owner)).rowcount:
                    raise ValueError("Cannot remove this meeting participant.")
                access_event("SFU removal requested",identity)
                self.log(db,key,name,"queued meeting removal "+identity)
                return {"queued":True}
            if action=="sfu_ticket":
                if policy["locked"] and not owner:
                    raise ValueError("Meeting locked by the owner.")
                self.calls.lobby.action(key,actor,{**data,"action":"call_join"},policy["waiting"])
                if room["encrypted_media"] and data.get("encryptedMedia") is not True:
                    raise ValueError("This meeting requires a compatible encrypted media client.")
                result=meet_sfu.ticket(channel,actor,policy)
                result["encryptedMedia"]=bool(room["encrypted_media"])
                meet_sfu.remember(db,key,actor,result,time(),digest(token) if not owner else None,channel)
                if owner and not room["encrypted_media"]:
                    result['outputs']=presenter_output.options()
                access_event("SFU presenter ticket" if result["publish"] else "SFU audience ticket")
                self.log(db,key,name,"issued SFU "+("presenter" if result["publish"] else "audience")+" admission")
                return result
            if action=="call_join" and (meet_sfu.endpoint() or room["encrypted_media"]):
                raise ValueError("This deployment uses LiveKit meetings.")
            if action in ("knock","call_join") and policy["locked"] and not owner:
                raise ValueError("Meeting locked by the owner.")
            if action in ("history","feed","send","to_task","edit_message","delete_message","pin","mark") and policy["days"] and not policy["hold"]:
                self.expire(db,key,policy["days"])
            if action in ("block_sender","unblock_sender"):
                return room_inbox.block(db,key,actor,data)
            if action in ("typing","feed"):
                now=time()
                self.typing={k:v for k,v in self.typing.items() if v[0]>now}
                if action=="typing":
                    active=data.get("active")
                    if type(active)!=bool or role=="viewer" or (policy["announcements"] and role not in ("owner","admin")):
                        raise ValueError("Typing unavailable.")
                    if active:
                        self.typing[key,actor["id"]]=(now+5,name)
                    else:
                        self.typing.pop((key,actor["id"]),None)
                    return {"ok":True}
                result=room_inbox.apply(db,key,actor,data)
                result["emojiVersion"]=room_emoji.version(db,key)
                blocked={r[0] for r in db.execute("SELECT subject FROM message_blocks WHERE room=? AND viewer=?",(key,actor["id"]))}
                channel=breakouts.seat(db,key,actor["id"])["channel"]
                cutoff=monotonic()-15
                result["directDevices"]=sum(peer["seen"]>=cutoff and peer["user"] not in blocked
                    for peer in self.calls.rooms.get(channel,{}).values())
                result["typing"]=[v[1] for (room_id,user),v in self.typing.items()
                                  if room_id==key and user!=actor["id"] and user not in blocked][:10]
                return result
            if action in ("preferences","mark_read"):
                return room_inbox.apply(db,key,actor,data)
            if action in room_workflows.ACTIONS:
                if not owner:raise ValueError("Only the workspace owner manages automation.")
                return room_workflows.management(self,db,key,data)
            if action in room_canvas.ACTIONS:
                if policy["days"] and not policy["hold"]:
                    self.expire(db,key,policy["days"])
                return room_canvas.perform(self,db,room,actor,data,policy)
            if action in room_whiteboard.ACTIONS:
                if policy["days"] and not policy["hold"]:
                    self.expire(db,key,policy["days"])
                return room_whiteboard.perform(self,db,room,actor,data,policy)
            if action in chat_transfers.ACTIONS:
                if policy["days"] and not policy["hold"]:
                    self.expire(db,key,policy["days"])
                return chat_transfers.perform(db,key,actor,data,policy)
            if action in ("post_file","fetch_post_file","poll","vote","close_poll","withdraw_vote"):
                if policy["days"] and not policy["hold"]:
                    self.expire(db,key,policy["days"])
                return post_extra(db,key,actor,data)
            if action in ("history","mark","send","edit_message","delete_message","pin"):
                result=messages(db,key,actor,data)
                if action in ("edit_message","delete_message","pin"):
                    self.log(db,key,name,action+" #"+str(result["id"]))
                return result
            if action in ("lobby","knock","admission","call_join","call_leave"):
                if action in ("lobby","admission") and not (owner or actor["cohost"]):
                    raise ValueError("Only hosts manage meeting admission.")
                gate=self.calls.lobby.action(key,actor,data,policy["waiting"])
                if action in ("lobby","knock","admission"):
                    if action=="admission":
                        access_event("admitted" if data["allow"] else "declined",self.calls.lobby.entries[(key,data["peer"])]["actor"])
                        self.log(db,key,name,"admitted a device" if data["allow"] else "declined a device")
                    if action=="knock":
                        if room["encrypted_media"] and not meet_sfu.endpoint():
                            raise ValueError("Encrypted meeting service unavailable.")
                        return dict(gate,sfu=bool(meet_sfu.endpoint()),encryptedMedia=bool(room["encrypted_media"]))
                    return gate
                if action=="call_join":
                    config=meet_access.ice_config()
                    access_event("direct join")
                    return dict(call_event(db,self.calls,key,actor,data,channel),ice=config,share=meet_sfu.can_share(actor,policy),mayRecord=recording.permitted(actor,policy))
                if data["peer"] not in self.calls.rooms.get(channel,{}):
                    return {}
            if action=="call_poll":
                return dict(call_event(db,self.calls,key,actor,data,channel),share=meet_sfu.can_share(actor,policy),mayRecord=recording.permitted(actor,policy))
            if action in ("call_feedback","call_leave","signal","remove_peer"):
                if action=="remove_peer":
                    peer=short(data.get("peer"),64,"device")
                    target=self.calls.rooms.get(channel,{}).get(peer,{})
                    access_event("direct removal",target.get("user",""))
                elif action=="call_leave":
                    access_event("direct leave")
                result=call_event(db,self.calls,key,actor,data,channel)
                if action=="remove_peer":
                    self.log(db,key,name,"removed direct meeting participant")
                return result
            if action=="decisions" and owner:
                if data.get("note") and not note_path(data["note"]).is_file():
                    raise ValueError("Source note unavailable.")
                return ProjectStore(self.root).decisions(key,data)
            if action=="to_task" and owner:
                return ProjectStore(self.root).from_message(db,key,data)
            if action=="describe_channel":
                if role not in ADMINS:
                    raise ValueError("Channel administration permission required.")
                text=short(data.get("description"),500,"channel description",True)
                if not all(c.isprintable() for c in text):
                    raise ValueError("Use a single line of plain text.")
                revision=data.get("version")
                if type(revision) is not int or revision!=room["description_version"]:
                    raise ValueError("Channel description changed. Review the new version and try again.")
                change_policy(db,key,dict(policy,description=text,**{field:bool(policy[field]) for field in
                    ("hold","announcements","locked","waiting","webinar","restrict_share")}))
                db.execute("UPDATE rooms SET description_version=description_version+1 WHERE id=?",(key,))
                self.log(db,key,name,"updated channel description")
                return {"description":text,"descriptionVersion":revision+1}
            if action=="channel_category" and owner:
                category=short(data.get("category"),60,"channel category",True)
                if category and not category.isprintable():
                    raise ValueError("Invalid category.")
                db.execute("UPDATE rooms SET category=? WHERE id=?",(category,key))
                self.log(db,key,name,"updated channel category")
                return {"ok":True}
            if action=="channels":
                if actor["scope"]!="workspace":
                    return [dict(id=key,title=room["title"],category=room["category"],announcements=policy["announcements"],private_channel=room["private_channel"])]
                return [dict(r) for r in db.execute("""SELECT id,title,category,private_channel,coalesce((SELECT announcements FROM room_policy WHERE room=rooms.id),0) announcements FROM rooms
                    WHERE space=? AND (private_channel=0 OR ?) ORDER BY category,title LIMIT 300""",(room["space"],owner))]
            if action=="documents":
                if actor["scope"]!="workspace":return [{"id":key,"title":room["title"]}]
                return [dict(row) for row in db.execute("SELECT id,title FROM rooms WHERE space=? AND (private_channel=0 OR ?) ORDER BY title LIMIT 300",(room["space"],owner))]
            if action=="new_document" and role in ADMINS and actor["scope"]=="workspace":
                return self.create(db,{"title":data["title"],"space":room["space"]},remote=not owner)
            if action in document_controls.ACTIONS:
                return document_controls.action(self,db,room,actor,data)
            if action=="state":return self.state(db,room,actor,data)
            if action=="download_file":
                file = db.execute("SELECT name,body FROM room_files WHERE room=? AND id=?", (key, data["file"])).fetchone()
                if not file:
                    raise ValueError("This file is unavailable in the current room.")
                return {"name":file["name"],"data":b64encode(file["body"]).decode("ascii")}
            if action=="edit":return self.edit(db,room,actor,data)
            if action=="invite" and role in ADMINS:
                invited=data.get("role")
                if invited not in ROLES or (invited=="admin" and not owner):
                    raise ValueError("Your role cannot issue that invitation.")
                scope=data.get("scope","room")
                if room["private_channel"] and scope!="room":
                    raise ValueError("Private channels require room-only invitations.")
                if scope not in ("room","workspace") or scope=="workspace" and actor["scope"]!="workspace":
                    raise ValueError("Your role cannot invite a member to this workspace.")
                policy=room_admin.access(db,room["space"])
                if not policy["allow_invites"] or scope=="workspace" and not policy["allow_workspace"]:
                    raise ValueError("Invitations restricted by workspace policy.")
                code=secrets.token_urlsafe(32)
                db.execute("DELETE FROM invitations WHERE expiry<?",(time(),))
                if db.execute("SELECT COUNT(*) FROM invitations WHERE room=?",(key,)).fetchone()[0]>=40:
                    raise ValueError("This room has too many outstanding invitations.")
                uses,hours=data.get("uses",1),data.get("hours",24)
                if type(uses)!=int or not 1<=uses<=30 or type(hours)!=int or not 1<=hours<=24:
                    raise ValueError("Choose 1–30 uses and 1–24 hours.")
                if uses>1 and (not owner or scope!="room" or invited not in ("viewer","commenter")):
                    raise ValueError("Only owners can issue group links for room viewers or commenters.")
                partner=""
                if data.get("partner","")!="":
                    partner=room_partners.organization(data["partner"])
                    if not owner or scope!="room" or invited not in ("viewer","commenter"):
                        raise ValueError("Partner access requires an owner and a room-only viewer or commenter.")
                db.execute("INSERT INTO invitations (key,room,role,expiry,scope,public_id,remaining,temporary,partner) VALUES (?,?,?,?,?,?,?,?,?)",
                           (digest(code),key,invited,int(time()+hours*3600),scope,uuid4().hex,uses,int(uses>1 or bool(partner)),partner))
                alias=meeting_links.issue(db,digest(code),data.get("password",""))
                self.log(db,key,name,"invited "+invited+(" from partner "+partner if partner else ""))
                return {"invitation":code,"meetingCode":alias}
            if action=="member" and role in ADMINS:
                member=db.execute("SELECT m.id,m.role,m.name,m.partner FROM members m JOIN rooms source ON source.id=m.room "
                                  "WHERE m.id=? AND ((m.room=? AND m.scope='room') OR (source.space=? AND m.scope='workspace' AND ?='workspace'))",
                                  (data["user"],key,room["space"],actor["scope"])).fetchone()
                desired=data.get("role")
                if not member or not owner and (member["role"]=="admin" or desired=="admin"):
                    raise ValueError("Your role cannot change that member.")
                if member["partner"] and desired not in ("revoke","viewer","commenter"):
                    raise ValueError("External members cannot be editors or administrators.")
                if desired=="revoke":
                    room_admin.revoke(db,self.calls,member["id"])
                elif desired in ROLES:
                    if desired!=member["role"]:
                        self.calls.revoke(member["id"])
                    db.execute("UPDATE members SET role=? WHERE id=?",(desired,member["id"]))
                else:raise ValueError("Invalid collaboration role.")
                self.log(db,key,name,desired+" "+member["name"])
                return {"ok":True}
            if action=="comment" and role in COMMENTERS:
                body=short(data["body"],5000,"comment")
                point=int(data.get("position",0))
                db.execute("INSERT INTO comments(room,actor,body,position,time) VALUES (?,?,?,?,?)",
                           (key,name,body,max(0,min(len(room["markdown"]),point)),time()))
                self.log(db,key,name,"commented")
                return {"ok":True}
            if action=="review":
                decision=data["decision"]
                if decision not in ("requested","approved","changes requested") or role not in (EDITORS if decision=="requested" else ADMINS):
                    raise ValueError("Your role cannot record this review action.")
                if data.get("base")!=room["head"]:raise ValueError("Review the current revision before recording a decision.")
                db.execute("INSERT INTO reviews(room,actor,revision,decision,body,time) VALUES (?,?,?,?,?,?)",
                           (key,name,room["head"],decision,short(data.get("body",""),5000,"review details",True),time()))
                self.log(db,key,name,decision+" review for revision "+str(room["head"]))
                return {"ok":True}
            if action=="publish" and owner:
                if not room["path"]:raise ValueError("This room has no linked Markdown file.")
                file=note_path(room["path"]);current=file.read_text(encoding="utf-8")
                if digest(current)!=room["file_digest"]:raise ValueError("The vault file changed. Export shared Markdown and reconcile it manually.")
                _,metadata=split_meta(current)
                updated=join_meta(room["markdown"],metadata,original=current)
                snapshot(file,current);write_atomic(file,updated)
                db.execute("UPDATE rooms SET file_digest=? WHERE id=?",(digest(updated),key))
                self.log(db,key,name,"published Markdown to the local vault")
                return {"ok":True}
        raise ValueError("Your collaboration role cannot perform this action.")
