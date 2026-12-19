"""Personal vault operations for the isolated desktop process only."""
from contextlib import contextmanager
from copy import deepcopy
import base64
import fcntl
import os
from pathlib import Path
import re
import stat
import time
import uuid

from . import secure_vault as vault


def private_root():
    root=Path.home()/".highhx-secrets"
    root.mkdir(mode=0o700,exist_ok=True)
    st=root.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
        raise ValueError("Private storage permissions required.")
    return root


@contextmanager
def locked(name, *, blocking=False):
    if not isinstance(name,str) or not re.fullmatch("[a-zA-Z0-9_-]{1,64}",name):
        raise ValueError("Invalid vault name.")
    root=private_root()
    fd=os.open(root/(name+".lock"),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        validate_file(os.fstat(fd))
        fcntl.flock(fd,fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
        path=root/(name+".hhv")
        if path.is_symlink():
            raise ValueError()
        if path.exists():
            validate_file(path.lstat())
        yield path
    finally:
        os.close(fd)


def validate_file(st):
    if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077
            or st.st_nlink!=1):
        raise ValueError("Private file permissions required.")


def extract_new(path,encoded):
    """Write directly to a user-selected new file, never to plaintext staging."""
    value=base64.b64decode(encoded,validate=True)
    if len(value)>8*1024**2:
        raise ValueError()
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


class Session:
    def __init__(self,path,master,*,create=False):
        if create:
            if len(master)<16:
                raise ValueError()
            vault.write(path,vault.seal({"items":{}},master))
        self.path=path
        self.master=master
        self.blob=vault.read(path)
        self.data=vault.unlock(self.blob,master)

    @property
    def items(self):
        return self.data["items"]

    def save(self,data,master=None):
        key=self.master if master is None else master
        if self.path.is_symlink() or vault.read(self.path)!=self.blob:
            raise ValueError("Vault changed outside this session.")
        validate_file(self.path.lstat())
        blob=vault.seal(data,key)
        vault.write(self.path,blob,replace=True)
        self.blob,self.data,self.master=blob,data,key

    def rotate(self,current,replacement):
        if len(replacement)<16:
            raise ValueError()
        vault.unlock(self.blob,current)
        self.save(self.data,replacement)

    def audit(self,operation,key):
        data=dict(self.data)
        data["access"]=[*data.get("access",[])[-999:],[int(time.time()),operation,key]]
        self.save(data)

    def filter(self,query="",scope="Active",folder="",tag=""):
        terms=query.casefold().split()
        seen={}
        for key,item in self.items.items():
            if item["deleted"]:
                continue
            row=item["versions"][-1]
            identity=tuple(row.get(k,"") for k in ("kind","account","url","value","notes"))
            seen.setdefault(identity,[]).append(key)
        duplicates={k for group in seen.values() if len(group)>1 for k in group}
        for key,item in self.items.items():
            if item["deleted"]!=(scope=="Trash"):
                continue
            if scope=="Favorites" and not item["favorite"]:
                continue
            if scope=="Duplicates" and key not in duplicates:
                continue
            if scope=="Documents" and not item["files"]:
                continue
            row=item["versions"][-1]
            if folder and row.get("folder","")!=folder:
                continue
            if tag and tag not in [s.strip() for s in row.get("tags","").split(",")]:
                continue
            text=" ".join(row.get(k,"") for k in ("title","folder","account","kind","tags","url")).casefold()
            if all(term in text for term in terms):
                yield key,row

    def change(self,action,key=None,value=None):
        data=deepcopy(self.data)
        if key is None:
            if action!="edit":
                raise ValueError()
            key=uuid.uuid4().hex
            data["items"][key]=dict(versions=[],favorite=False,deleted=False,files={})
        item=data["items"][key]
        versions=item["versions"]
        if action=="recover":
            item["deleted"]=False
        elif item["deleted"]:
            raise ValueError()
        elif action=="trash":
            item["deleted"]=True
        elif action=="favorite":
            item["favorite"]=not item["favorite"]
        elif action=="revert":
            if type(value)!=int or not 0<=value<len(versions):
                raise ValueError()
            versions.append(dict(versions[value],time=int(time.time())))
        elif action=="edit":
            row=dict(versions[-1]) if versions else {}
            for name in ("title","kind","folder","tags","account","url","value","notes"):
                entry=value.get(name,row.get(name,""))
                if not isinstance(entry,str) or "\x00" in entry or len(entry)>65536:
                    raise ValueError()
                row[name]=entry
            if not all(row[k].strip() for k in ("title","kind","value")):
                raise ValueError()
            row["time"]=int(time.time())
            versions.append(row)
        elif action=="attach":
            path=Path(value)
            if path.name in item["files"] or not path.name.isprintable() or path.stat().st_size>8*1024**2:
                raise ValueError()
            raw=vault.read(path)
            if len(raw)>8*1024**2:
                raise ValueError()
            item["files"][path.name]=base64.b64encode(raw).decode("ascii")
        elif action=="detach":
            del item["files"][value]
        else:
            raise ValueError()
        self.save(data)
        return key
