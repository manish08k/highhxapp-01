"""Chromium native host. A single approval per process, with no desktop IPC."""
import json
import os
from pathlib import Path
import re
import struct
import sys
from urllib.parse import urlsplit


def origin(value):
    if not isinstance(value,str) or not value.isascii() or not value.isprintable() or len(value)>2048:
        raise ValueError()
    url=urlsplit(value)
    if (url.scheme!="https" or url.username is not None or not url.hostname or url.port==0
            or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?",url.netloc)):
        raise ValueError()
    return "https://"+url.hostname+(":"+str(url.port) if url.port not in (None,443) else "")


def decode(stream):
    length,=struct.unpack("=I",stream.read(4))
    if not 1<=length<=4096:
        raise ValueError()
    data=stream.read(length)
    if len(data)!=length:
        raise ValueError()
    req=json.loads(data)
    if (not isinstance(req,dict) or set(req)!={"site","action","vault"}
            or req["action"] not in ("fill","save") or not re.fullmatch("[A-Za-z0-9_-]{1,64}",req["vault"])
            or origin(req["site"])!=req["site"]):
        raise ValueError()
    return req


def matching(session,site):
    for key,item in session.items.items():
        row=item["versions"][-1]
        if item["deleted"] or row["kind"]!="login" or not row["account"]:
            continue
        try:
            if origin(row["url"])==site:
                yield key,row
        except ValueError:
            continue


def interact(req):
    import tkinter as tk
    from tkinter import simpledialog, messagebox
    from .vault_session import Session, locked

    class PrivateRoot(tk.Tk):
        def readprofile(self,*args):
            return

    root=PrivateRoot()
    root.withdraw()
    root.after(120000,lambda:os._exit(1))
    site=req["site"]
    title="HIGHHX Vault · "+req["vault"]

    def ask(label,secret=False):
        result=simpledialog.askstring(title,site+"\n"+label,parent=root,show="•" if secret else "")
        if not result:
            raise ValueError()
        return result

    try:
        with locked(req["vault"]) as path:
            if not path.is_file():
                raise ValueError()
            session=Session(path,ask("Master password for browser "+req["action"],True))
            logins=list(matching(session,site))
            if req["action"]=="save":
                user=ask("Account to save")
                if not user.isprintable() or len(user)>254:
                    raise ValueError()
                value=ask("Login password to store",True)
                if value!=ask("Repeat login password",True):
                    raise ValueError()
                same=[key for key,row in logins if row["account"]==user]
                if len(same)>1:
                    raise ValueError()
                prompt="Update saved password" if same else "Save new login"
                if not messagebox.askyesno(title,f"{prompt} for {user!r} on {site}?",parent=root):
                    return {"ok":False}
                if same:
                    session.change("edit",same[0],{"value":value})
                else:
                    session.change("edit",value=dict(kind="login",title=site,url=site,account=user,value=value))
                return {"ok":True}
            if not logins:
                messagebox.showinfo(title,"No saved login for "+site,parent=root)
                return {"ok":False}
            chosen=1
            if len(logins)>1:
                options="\n".join(f"{n}. {row['account'][:120]!r}" for n,(_,row) in enumerate(logins,1))
                chosen=simpledialog.askinteger(title,site+"\nSelect account number\n"+options,
                                               minvalue=1,maxvalue=len(logins),parent=root)
                if not chosen:
                    return {"ok":False}
            key,row=logins[chosen-1]
            if not messagebox.askyesno(title,f"Fill {row['account']!r} at {site}?\n"
                                       "The browser extension and this site will receive the password.",parent=root):
                return {"ok":False}
            session.audit("browser-fill",key)
            return dict(ok=True,account=row["account"],value=row["value"])
    finally:
        root.destroy()


def main():
    import resource
    import stat
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if not stat.S_ISFIFO(os.fstat(1).st_mode) or not stat.S_ISFIFO(os.fstat(0).st_mode):
        return 1
    try:
        if len(sys.argv)!=2 or not re.fullmatch("chrome-extension://[a-p]{32}/",sys.argv[1]):
            raise ValueError()
        registration=json.loads((Path.home()/".highhx-secrets"/"browser.json").read_text())
        if registration["origin"]!=sys.argv[1]:
            raise ValueError()
        reply=interact(decode(sys.stdin.buffer))
    except Exception:
        reply={"ok":False}
    data=json.dumps(reply).encode()
    sys.stdout.buffer.write(struct.pack("=I",len(data))+data)
    sys.stdout.buffer.flush()
    return 0


def register(browser,extension=None):
    """Register one installed extension. Trust is revoked before replacing a registration."""
    from .vault_session import private_root
    if sys.platform=="darwin":
        parent=Path.home()/"Library/Application Support"
        paths={"chrome":"Google/Chrome","edge":"Microsoft Edge","chromium":"Chromium"}
    elif sys.platform.startswith("linux"):
        parent=Path.home()/".config"
        paths={"chrome":"google-chrome","edge":"microsoft-edge","chromium":"chromium"}
    else:
        raise ValueError("Unsupported browser platform.")
    directory=parent/paths[browser]/"NativeMessagingHosts"
    manifest=directory/"com.highhx.vault.json"
    root=private_root()
    registration=root/"browser.json"
    if not extension:
        registration.unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        return
    if not re.fullmatch("[a-p]{32}",extension):
        raise ValueError("Invalid extension ID.")
    import tkinter
    import shlex
    import tempfile
    if not tkinter.TkVersion:
        raise ValueError()
    executable=Path(sys.executable)
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError()
    directory.mkdir(parents=True,mode=0o700,exist_ok=True)
    host=root/"vault-browser"
    chrome_origin="chrome-extension://"+extension+"/"
    spec=dict(name="com.highhx.vault",description="HIGHHX Vault login approval",path=str(host),
              type="stdio",allowed_origins=[chrome_origin])

    def replace(path,contents,mode):
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,mode="w") as stream:
            os.fchmod(stream.fileno(),mode)
            stream.write(contents)
        os.replace(stream.name,path)

    registration.unlink(missing_ok=True)
    replace(host,"#!/bin/sh\nexec "+shlex.quote(str(executable))+' -I -m highhxapp.vault_browser "$@"\n',0o700)
    replace(manifest,json.dumps(spec),0o600)
    replace(registration,json.dumps({"origin":chrome_origin}),0o600)


if __name__=="__main__":
    sys.exit(main())
