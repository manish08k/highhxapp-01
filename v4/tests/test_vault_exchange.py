import base64
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from highhxapp.vault_exchange import csv_logins,health,merge,pack,unpack


class Transfers(unittest.TestCase):
    def test_bitwarden(self):
        import json
        from highhxapp.vault_exchange import bitwarden
        doc=dict(encrypted=False,folders=[dict(id="folder",name="Work")],items=[
            dict(name="Service",folderId="folder",type=1,login=dict(username="user",password="secret",
                 uris=[dict(uri="https://example.org/")],totp="excluded")),
            dict(name="A note",type=2,notes="private note"),dict(type=3,name="card")])
        records,skipped=bitwarden(json.dumps(doc).encode())
        self.assertEqual(skipped,1)
        self.assertEqual(records[0]["folder"],"Work")
        self.assertNotIn("excluded",str(records))
        vault={}
        self.assertEqual(merge(vault,records),2)
        self.assertEqual(merge(vault,records),0)
        with self.assertRaises(ValueError):
            bitwarden(b'{"encrypted":false,"items":[],"items":[]}')
        doc["encrypted"]=True
        with self.assertRaises(ValueError):
            bitwarden(json.dumps(doc).encode())

    def test_import(self):
        items={}
        records=csv_logins(b"name,login_username,login_password\nA,user,example\nB,user,example\n")
        self.assertEqual(merge(items,records),2)
        self.assertEqual(merge(items,records),0)
        with tempfile.TemporaryDirectory() as folder:
            corpus=Path(folder)/"checks"
            corpus.write_text("C3499C2729730A7F807EFB8676A92DCB6F8A3F8F:1\n")
            report=health(items,corpus)
            self.assertNotIn("example",str(report))
            for flags in report["findings"].values():
                self.assertEqual(flags,["short","reused","breached"])

    @unittest.skipUnless(shutil.which("gpg"),"GnuPG required")
    def test_transfer(self):
        with tempfile.TemporaryDirectory() as home,patch.dict(os.environ,GNUPGHOME=home):
            def command(*args):
                return subprocess.run(["gpg","--batch","--no-options","--pinentry-mode","loopback",
                                       "--passphrase","",*args],capture_output=True,check=True).stdout
            try:
                command("--quick-gen-key","Test <test@example.invalid>","ed25519","sign","1d")
                key=next(line.split(":")[9] for line in command("--with-colons","--list-keys").decode().splitlines() if line.startswith("fpr:"))
                command("--quick-add-key",key,"cv25519","encrypt","1d")
                items=[{"title":"demo","value":"test secret"}]
                encrypted=pack(items,key,[key])
                self.assertNotIn(b"test secret",encrypted)
                self.assertEqual(unpack(encrypted,key),items)
                with self.assertRaises(ValueError):
                    unpack(encrypted,"0"*40)
                from highhxapp.secure_vault import run,seal,unlock
                from types import SimpleNamespace
                source=Path(home)/"original"
                restored=Path(home)/"restored"
                kit=Path(home)/"kit"
                records={}
                merge(records,items)
                source.write_bytes(seal({"items":records,"remote":{"token":"excluded"}},"original"))
                with patch("highhxapp.secure_vault.prompt",side_effect=["original","AUTHORIZE","RECOVER","replacement master","replacement master"]):
                    run(SimpleNamespace(action="recovery-kit",file=kit,signer=key,recipient=key),source)
                    run(SimpleNamespace(action="recover-kit",file=kit,signer=key),restored)
                recovered=unlock(restored.read_bytes(),"replacement master")
                self.assertEqual(set(recovered),{"items"})
                self.assertEqual(next(iter(recovered["items"].values()))["versions"][0]["value"],"test secret")
                with self.assertRaises(ValueError):
                    unpack(kit.read_bytes(),key)
                from highhxapp.collaboration_store import CollaborationStore
                store=CollaborationStore(Path(home))
                room=store.action(dict(action="create",title="Research"),True)["id"]
                def owner(action,**kwargs):
                    return store.action(dict(action=action,room=room,**kwargs),True)
                def join(role):
                    code=owner("invite",role=role)["invitation"]
                    return store.action(dict(action="join",name=role,invitation=code))
                admin,reader=join("admin"),join("viewer")
                owner("create_team",name="Developers")
                team=owner("teams")["teams"][0]["id"]
                def call(user,action,**fields):
                    return store.action(dict(action=action,room=room,team=team,**fields),token=user["token"])
                if os.getenv("HIGHHX_ROOM_BROWSER"):
                    self.https_transfer(home,store,owner,team,key,source)
                scope=["https://rooms.example",room,team,1]
                blob=pack(items,key,[key],scope=scope)
                fields=dict(payload=base64.b64encode(blob).decode(),revision=0)
                for user in (admin,reader):
                    owner("team_member",member=user["user"],team=team,enabled=True)
                with self.assertRaises(ValueError):
                    call(reader,"package_publish",**fields)
                from highhxapp.vault_links import scope as transfer_scope
                import time
                link="a"*32
                expires=int(time.time())+600
                binding=transfer_scope({"origin":"https://rooms.example","room":room},team,link,expires)
                transfer=dict(link=link,expires=expires,payload=base64.b64encode(pack(items,key,[key],scope=binding)).decode())
                with self.assertRaises(ValueError):
                    call(reader,"package_link_create",**transfer)
                call(admin,"package_link_create",**transfer)
                sealed=base64.b64decode(call(reader,"package_link_read",link=link)["payload"])
                self.assertEqual(unpack(sealed,key,scope=binding),items)
                with self.assertRaises(ValueError):
                    unpack(sealed,key,scope=binding[:-1]+[expires+1])
                call(admin,"package_link_revoke",link=link)
                with self.assertRaises(ValueError):
                    call(reader,"package_link_read",link=link)
                self.assertEqual(call(admin,"package_publish",**fields)["revision"],1)
                self.assertEqual(next(t["snapshot"] for t in owner("teams")["teams"] if t["id"]==team),1)
                with self.assertRaises(ValueError):
                    call(admin,"package_publish",**fields)
                payload=base64.b64decode(call(reader,"package_read")["payload"])
                self.assertNotIn(b"test secret",payload)
                self.assertEqual(unpack(payload,key,scope=scope),items)
                with self.assertRaises(ValueError):
                    unpack(payload,key,scope=scope[:-1]+[2])
                with self.assertRaises(ValueError):
                    unpack(payload[:-8],key,scope=scope)
                owner("team_member",member=reader["user"],team=team,enabled=False)
                self.assertEqual(call(reader,"package_list"),[])
                with self.assertRaises(ValueError):
                    call(reader,"package_read")
            finally:
                subprocess.run(["gpgconf","--kill","gpg-agent"],capture_output=True)

    def https_transfer(self,home,store,owner,team,key,source):
        import ssl
        from threading import Thread
        from types import SimpleNamespace
        from highhxapp.collaboration_http import RoomHTTPServer
        from highhxapp.secure_vault import run,seal,unlock
        from highhxapp.vault_remote import request
        root=Path(home)
        config=root/"openssl.cnf"
        cert=root/"server.pem"
        private=root/"server.key"
        config.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=server\n"
                          "[dn]\nCN=localhost\n[server]\nsubjectAltName=IP:127.0.0.1\n")
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                        "-config",str(config),"-keyout",str(private),"-out",str(cert)],
                       capture_output=True,check=True,timeout=20)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert,private)
        reader=root/"reader"
        reader.write_bytes(seal({"items":{}},"reader"))
        owner("create_team",name="Remote")
        group=next(t["id"] for t in owner("teams")["teams"] if t["id"]!=team)
        def invoke(path,action,*answers,**fields):
            with patch("highhxapp.secure_vault.prompt",side_effect=answers):
                run(SimpleNamespace(action=action,**fields),path)
        with RoomHTTPServer(("127.0.0.1",0),store,"",context) as server:
            origin=server.origin="https://127.0.0.1:"+str(server.server_port)
            worker=Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                with self.assertRaises(ssl.SSLCertVerificationError):
                    request(origin,{"action":"package_list"})
                with patch.dict(os.environ,SSL_CERT_FILE=str(cert)):
                    for path,password,role in [(source,"original","admin"),(reader,"reader","viewer")]:
                        code=owner("invite",role=role)["invitation"]
                        invoke(path,"team-join",password,"JOIN",code,"remote-"+role,"",origin=origin)
                        uid=next(m["id"] for m in owner("directory")["members"] if m["name"]=="remote-"+role)
                        owner("team_member",member=uid,team=group,enabled=True)
                    ids=list(unlock(source.read_bytes(),"original")["items"])
                    invoke(source,"team-publish","original","PUBLISH",team=group,signer=key,recipient=[key],revision=0,item=ids)
                    invoke(reader,"team-import","reader","IMPORT",team=group,signer=key)
                    records=unlock(reader.read_bytes(),"reader")["items"]
                    self.assertEqual(next(iter(records.values()))["versions"][0]["value"],"test secret")
                    with self.assertRaisesRegex(SystemExit,"No newer"):
                        invoke(reader,"team-import","reader",team=group,signer=key)
            finally:
                server.shutdown()
                worker.join()
