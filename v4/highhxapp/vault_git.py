"""Interactive, read-only Git credential helper for exact HTTPS repository URLs."""
import getpass
import os
import re
import stat
import sys
import warnings
from urllib.parse import urlsplit

from .vault_developer import REFERENCE
from .vault_session import Session, locked


def request(stream):
    values = {}
    for _ in range(64):
        line = stream.readline(4097)
        if line in (b"\n", b""):
            break
        if len(line) > 4096 or not line.endswith(b"\n"):
            raise ValueError()
        key, sep, value = line[:-1].decode("utf-8").partition("=")
        if not sep or not value.isprintable() or key in values:
            raise ValueError()
        if key.endswith("[]"):
            continue
        if key not in ("protocol", "host", "path", "username"):
            raise ValueError()
        values[key] = value
    else:
        raise ValueError()
    if values.get("protocol") != "https":
        raise ValueError()
    host = values.get("host", "")
    path = values.get("path", "")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", host):
        raise ValueError()
    if not all(re.fullmatch(r"[A-Za-z0-9_~.-]+", part) and part not in (".", "..")
               for part in path.split("/")):
        raise ValueError()
    url = "https://" + host + "/" + path
    parts = urlsplit(url)
    if not parts.hostname or parts.port == 0:
        raise ValueError()
    return url, values.get("username")


def approved(session, key, target, username, confirm):
    item = session.items[key]
    row = item["versions"][-1]
    if item["deleted"] or row["kind"] != "login" or row["url"] != target:
        raise ValueError()
    account, value = row["account"], row["value"]
    if username is not None and username != account:
        raise ValueError()
    if not all(v and v.isprintable() and len(v.encode()) <= 4096 for v in (account, value)):
        raise ValueError()
    if confirm(target, account) is not True:
        raise ValueError()
    session.audit("git", key)
    return ("username=" + account + "\npassword=" + value + "\n\n").encode()


def main():
    if len(sys.argv) != 3:
        return 1
    ref = REFERENCE.fullmatch(sys.argv[1])
    if not ref:
        return 1
    if sys.argv[2] in ("store", "erase"):
        # Git sends these notifications after use. Never persist incoming secrets.
        for _ in range(64):
            if sys.stdin.buffer.readline(65537) in (b"", b"\n"):
                return 0
        return 1
    try:
        if sys.argv[2] != "get" or not stat.S_ISFIFO(os.fstat(1).st_mode):
            return 1
        target, username = request(sys.stdin.buffer)
        name, key = ref.groups()
        with locked(name) as path, open("/dev/tty", "w", encoding="utf-8") as tty, warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            def confirm(url, account):
                tty.write(f"Release credential for {account!r} to the calling Git client for {url}?\n")
                tty.flush()
                return getpass.getpass("Type AUTHORIZE to allow once: ", stream=tty) == "AUTHORIZE"
            session = Session(path, getpass.getpass(f"Unlock {name} for Git ({target}): ", stream=tty))
            reply = approved(session, key, target, username, confirm)
        sys.stdout.buffer.write(reply)
        sys.stdout.buffer.flush()
        return 0
    except Exception:
        print("Git credential unavailable or declined.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
