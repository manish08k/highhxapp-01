"""Run the invitation-only TLS service without starting the desktop application."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
from threading import Event
from urllib.parse import urlsplit


def origin():
    parsed = urlsplit(os.environ.get("HIGHHX_COLLAB_URL", ""))
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.port == 0
            or any(c.isspace() or c in "\\%" for c in parsed.netloc)):
        raise ValueError("Set HIGHHX_COLLAB_URL to the public HTTPS origin.")
    return "https://" + parsed.netloc


def run(args):
    workspace = Path(os.environ.get("NOTES_DIR", ""))
    if not workspace.is_absolute() or not workspace.is_dir():
        raise ValueError("Set NOTES_DIR to an existing absolute workspace directory.")
    public = origin()
    from .collaboration_http import CollaborationListener
    from .collaboration_store import CollaborationStore
    store = CollaborationStore(workspace.resolve())
    if args.command == "list":
        records = store.action({"action": "list"}, True)
        print(json.dumps([{k: row[k] for k in ("id", "title", "workspace")} for row in records]))
        return
    if args.command == "create":
        room = store.action(dict(action="create", title=args.title, visibility="private"), True)
        print(room["id"])
        return
    if args.command == "invite":
        if not sys.stdout.isatty():
            raise ValueError("Use an interactive terminal to display a single-use invitation.")
        response = store.action(dict(action="invite", room=args.room, role=args.role,
                                     scope="room", hours=args.hours, uses=1), True)
        print(public + "/#" + response["invitation"])
        return
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    listener = CollaborationListener(store)
    try:
        with store.db.transaction() as db:
            db.execute("SELECT id FROM rooms LIMIT 1")
        listener.start()
        if not listener.server:
            raise ValueError("Room service failed to start. Check TLS keys, origin and bind address.")
        store.start(lambda category: print("Maintenance failed", category, file=sys.stderr, flush=True))
        print("Serving rooms at", public, flush=True)
        stop.wait()
    finally:
        listener.close()
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("serve")
    actions.add_parser("list")
    actions.add_parser("create").add_argument("title")
    invite = actions.add_parser("invite")
    invite.add_argument("room")
    invite.add_argument("--role", choices=("viewer","commenter","editor","admin"), default="viewer")
    invite.add_argument("--hours", type=int, choices=range(1,25), default=1)
    os.umask(0o077)
    try:
        run(parser.parse_args())
    except (OSError, ValueError, RuntimeError) as error:
        print("Room host failed. Check workspace, configuration and room permissions.",
              type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
