"""Opt-in bounded media intake. Originals stay outside the shared asset tree."""
from pathlib import Path
import json
import os
import stat
import tempfile
from time import time
from uuid import uuid4

from .media import encode

SCHEMA=(
    "CREATE TABLE image_watch(id INTEGER PRIMARY KEY CHECK(id=1),fmt TEXT,quality INTEGER,size INTEGER)",
    """CREATE TABLE watched_sources(name TEXT PRIMARY KEY,stamp TEXT NOT NULL,job TEXT NOT NULL)""",
)
FORMATS=("PNG","WEBP","JPEG","AVIF")
EXTENSIONS={".png",".jpg",".jpeg",".webp",".avif",".tif",".tiff",".bmp",".heic",".heif"}


def settings(data):
    fmt,q,size=data.get("fmt"),data.get("quality"),data.get("size")
    if fmt not in FORMATS or type(q)!=int or not 1<=q<=100 or type(size)!=int or not 1<=size<=8192:
        raise ValueError("Check watch format, quality and maximum image edge.")
    return fmt,q,size


def signature(info):
    return f"{info.st_dev}:{info.st_ino}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}"


class ImageInbox:
    def __init__(self,root,queue,assets):
        self.folder=root/"_media-inbox"
        self.queue=queue
        self.assets=assets
        self.next_check=0
        self.error=""

    def directory(self):
        if not hasattr(os,"O_NOFOLLOW") or not hasattr(os,"O_DIRECTORY"):
            raise ValueError("This platform cannot safely monitor the intake directory.")
        self.folder.mkdir(mode=0o700,exist_ok=True)
        info=self.folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode&0o077 or info.st_uid!=os.getuid():
            raise ValueError("The image inbox needs a private local directory.")
        return self.folder

    def action(self,data):
        with self.queue.db.transaction() as db:
            if data.get("action")=="enable":
                values=settings(data)
                self.directory()
                db.execute("INSERT OR REPLACE INTO image_watch VALUES(1,?,?,?)",values)
                self.next_check=0
            elif data.get("action")=="disable":
                db.execute("DELETE FROM image_watch")
                self.error=""
            elif data.get("action")!="status":
                raise ValueError("Invalid image watch action.")
            row=db.execute("SELECT * FROM image_watch").fetchone()
            return dict(folder=str(self.folder),settings=dict(row) if row else None,error=self.error)

    def scan(self):
        now=time()
        if now<self.next_check:
            return
        self.next_check=now+10
        with self.queue.db.transaction() as db:
            if not db.execute("SELECT 1 FROM image_watch").fetchone():
                return
        try:
            self.error=""
            candidates=[]
            with os.scandir(self.directory()) as entries:
                for i,item in enumerate(entries):
                    if i>=5000:
                        raise ValueError("Keep the image inbox below 5000 entries.")
                    if item.name.startswith(".") or Path(item.name).suffix.lower() not in EXTENSIONS or not item.name.isprintable():
                        continue
                    info=item.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or now-info.st_mtime<5:
                        continue
                    if info.st_size>32*1024**2:
                        self.error="Files above 32 MiB skipped."
                        continue
                    candidates.append((item.name,signature(info)))
        except (ValueError,OSError):
            self.error="Check inbox permissions, file availability and 5000-entry limit."
            return
        if not candidates:
            return
        with self.queue.db.transaction() as db:
            config=db.execute("SELECT * FROM image_watch").fetchone()
            if not config:
                return
            available=min(5,90-db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running','cancelling')").fetchone()[0])
            db.execute("""DELETE FROM jobs WHERE kind='inbox-image' AND state IN ('completed','failed','cancelled')
                       AND id NOT IN (SELECT id FROM jobs WHERE kind='inbox-image' ORDER BY updated DESC LIMIT 300)""")
            done=dict(db.execute("SELECT name,stamp FROM watched_sources"))
            for name,stamp in candidates:
                if available<=0:
                    break
                if done.get(name)==stamp:
                    continue
                key=uuid4().hex
                payload=json.dumps(dict(name=name,stamp=stamp,fmt=config["fmt"],quality=config["quality"],size=config["size"]))
                db.execute("INSERT INTO jobs VALUES(?,?,?,-5,'queued',0,'Inbox image',NULL,0,2,?,?,?)",
                           (key,"inbox-image",payload,now,now,now))
                db.execute("INSERT OR REPLACE INTO watched_sources VALUES(?,?,?)",(name,stamp,key))
                available-=1

    def process(self,context,payload):
        name=payload.get("name")
        fmt,q,size=settings(payload)
        if not isinstance(name,str) or name.startswith(".") or Path(name).name!=name or Path(name).suffix.lower() not in EXTENSIONS:
            raise ValueError("Invalid inbox image.")
        with self.queue.db.transaction() as db:
            if not db.execute("SELECT 1 FROM watched_sources WHERE name=? AND stamp=? AND job=?",
                              (name,payload.get("stamp"),context.key)).fetchone():
                raise ValueError("Inbox source was superseded.")
        if self.assets.is_symlink():
            raise ValueError("A local asset folder is required.")
        destination=self.assets/("optimized-"+context.key+"."+fmt.lower())
        if not destination.exists():
            context.progress("Reading inbox image",10)
            folder=os.open(self.directory(),os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
            try:
                with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=folder),"rb") as stream:
                    info=os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or signature(info)!=payload["stamp"]:
                        raise ValueError("Inbox image changed before processing.")
                    raw=stream.read(32*1024**2+1)
                    if len(raw)!=info.st_size or signature(os.fstat(stream.fileno()))!=payload["stamp"]:
                        raise ValueError("Inbox image changed during processing.")
            finally:
                os.close(folder)
            with tempfile.TemporaryDirectory(dir=self.directory()) as tmp:
                source=Path(tmp)/("source"+Path(name).suffix)
                source.write_bytes(raw)
                context.progress("Compressing inbox image",35)
                body,_=encode(source,quality=q,size=size,fmt=fmt)
            with tempfile.NamedTemporaryFile(dir=self.assets,prefix=".watched-") as out:
                out.write(body);out.flush();os.fsync(out.fileno())
                context.checkpoint()
                os.link(out.name,destination)
        if destination.is_symlink() or not destination.is_file():
            raise ValueError("Invalid image output.")
        return {"name":destination.name,"source":name,"bytes":destination.stat().st_size}
