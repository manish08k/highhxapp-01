"""Opt-in desktop owner notification bridge. Never send message or room content."""
import re
from time import time
from urllib.parse import urlsplit
from urllib.request import build_opener, Request
from .package_registry import NoRedirects
from .workspace_center import unread

SCHEMA = ("""CREATE TABLE connect_delivery(
    destination TEXT PRIMARY KEY, position INTEGER NOT NULL, retry REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0)""",)


def endpoint(config):
    server = config["ntfy_server"].rstrip("/")
    topic = config["ntfy_topic"]
    url = urlsplit(server)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.port == 0
            or url.fragment or url.query or not re.fullmatch(r"[a-zA-Z0-9_-]{4,64}", topic)
            or not server.isascii() or not server.isprintable() or " " in server or "\\" in server):
        raise ValueError("Choose an HTTPS notification server and valid topic.")
    return server + "/" + topic


def subscribe(store, destination, enabled, config):
    if destination not in ("desktop","phone") or type(enabled) is not bool:
        raise ValueError("Select a notification destination.")
    if destination == "phone" and enabled:
        endpoint(config)
    with store.db.transaction() as db:
        if enabled:
            db.execute("""INSERT OR IGNORE INTO connect_delivery(destination,position)
                          SELECT ?,coalesce(max(id),0) FROM messages""",(destination,))
        else:
            db.execute("DELETE FROM connect_delivery WHERE destination=?",(destination,))


def settings(store):
    if not store.db.path.exists():
        return []
    with store.db.transaction() as db:
        return [row[0] for row in db.execute("SELECT destination FROM connect_delivery")]


def deliver(store, config, desktop):
    if not store.db.path.exists():
        return
    now = time()
    with store.db.transaction() as db:
        ready = db.execute("SELECT * FROM connect_delivery WHERE retry<=?",(now,)).fetchall()
        if not ready:
            return
        floor = min(row["position"] for row in ready)
        latest = max((item["message"] for item in unread(db,now,floor)),default=0)
    for row in ready:
        if latest <= row["position"]:
            continue
        name = row["destination"]
        with store.db.transaction() as db:
            if not db.execute("""UPDATE connect_delivery SET retry=?
                    WHERE destination=? AND position=? AND retry<=?""",
                    (now+60,name,row["position"],now)).rowcount:
                continue
        body = "New activity in HIGHHX Connect. Open your workspace inbox."
        try:
            if name == "phone":
                req = Request(endpoint(config()),data=body.encode(),headers={"Title":"HIGHHX Connect"})
                with build_opener(NoRedirects()).open(req,timeout=8) as response:
                    if not 200 <= response.status < 300:
                        raise OSError()
            else:
                desktop.notify("HIGHHX Connect",body)
        except (ValueError,OSError,TimeoutError):
            attempts = min(8,row["attempts"]+1)
            state = (row["position"],now+min(3600,20*2**attempts),attempts)
        else:
            state = (latest,0,0)
        with store.db.transaction() as db:
            db.execute("""UPDATE connect_delivery SET position=?,retry=?,attempts=?
                       WHERE destination=? AND retry=?""",(*state,name,now+60))
