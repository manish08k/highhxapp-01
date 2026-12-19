from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest

from highhxapp import connect_alerts
from highhxapp.collaboration_store import CollaborationStore


class OwnerDelivery(unittest.TestCase):
    def test_notices(self):
        with tempfile.TemporaryDirectory() as temp:
            store = CollaborationStore(Path(temp))
            room = store.action(dict(action="create", title="Private title"), True)["id"]
            code = store.action(dict(action="invite", room=room, role="editor"), True)["invitation"]
            token = store.action(dict(action="join", invitation=code, name="Person"))["token"]
            events = []

            class Desktop:
                @staticmethod
                def notify(*args):
                    events.append(args)

            def send(nonce):
                store.action(dict(action="send", room=room, nonce=nonce, body="Private body"), token=token)

            send("before")
            connect_alerts.subscribe(store, "desktop", True, {})
            connect_alerts.deliver(store, dict, Desktop)
            self.assertFalse(events)
            send("after")
            connect_alerts.deliver(store, dict, Desktop)
            connect_alerts.deliver(store, dict, Desktop)
            self.assertEqual(len(events), 1)
            self.assertNotIn("Private", str(events))
            connect_alerts.subscribe(store, "desktop", False, {})
            send("later")
            connect_alerts.deliver(store, dict, Desktop)
            self.assertEqual(len(events), 1)
            with self.assertRaises(ValueError):
                connect_alerts.subscribe(store, "phone", True, dict(ntfy_server="http://localhost", ntfy_topic="topic"))

    @unittest.skipIf(sys.platform == "win32", "POSIX-only Git helper")
    def test_git_scope(self):
        from highhxapp.vault_git import approved, request
        from highhxapp.vault_session import Session
        request_body = b"protocol=https\nhost=example.org\npath=org/team.git\n\n"
        url, account = request(BytesIO(request_body))
        for invalid in [b"protocol=http\nhost=example.org\npath=org/team.git\n",
                        b"protocol=https\nhost=example.org\n",
                        b"protocol=https\nhost=example.org\npath=../repo\n"]:
            with self.assertRaises(ValueError):
                request(BytesIO(invalid))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "vault"
            session = Session(path, "temporary test password", create=True)
            key = session.change("edit", value=dict(title="Team", kind="login", account="user",
                                                     url=url, value="test-sentinel"))
            for target, name, allow in [(url+"2", account, True), (url, "other", True), (url, account, False)]:
                with self.assertRaises(ValueError):
                    approved(session, key, target, name, lambda *_: allow)
            self.assertEqual(approved(session, key, url, account, lambda *_: True),
                             b"username=user\npassword=test-sentinel\n\n")
            self.assertNotIn(b"test-sentinel", path.read_bytes())
            reopened = Session(path, "temporary test password")
            self.assertEqual(reopened.data["access"][-1][1], "git")

    @unittest.skipIf(sys.platform == "win32", "POSIX native host")
    def test_browser_origin(self):
        import json
        import struct
        from highhxapp.vault_browser import decode, matching
        from highhxapp.vault_session import Session

        def read(site, **options):
            payload = json.dumps(dict(action="fill", vault="personal", site=site, **options)).encode()
            return decode(BytesIO(struct.pack("=I", len(payload)) + payload))

        site = "https://example.org"
        self.assertEqual(read(site)["site"], site)
        for invalid in ("http://example.org", site+"/", site+"@other.com", site+":0", site+"/login"):
            with self.assertRaises(ValueError):
                read(invalid)
        with self.assertRaises(ValueError):
            read(site, password="untrusted")
        with tempfile.TemporaryDirectory() as temp:
            session = Session(Path(temp)/"records", "temporary test password", create=True)
            for url in (site+"/signin", site+":8443", site+".other.org", "https://sub.example.org"):
                session.change("edit", value=dict(title="Login", account="user", value="test", url=url, kind="login"))
            entries = list(matching(session, site))
            self.assertEqual(len(entries), 1)
            session.change("trash", entries[0][0])
            self.assertEqual(list(matching(session, site)), [])
