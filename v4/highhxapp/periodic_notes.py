"""Portable calendar notes. Publish complete files without overwriting concurrent edits."""
from datetime import date, timedelta
from pathlib import Path
import os
import re
import tempfile


class PeriodicNotes:
    def __init__(self, root: Path) -> None:
        self.root = root

    def request(self, data, default=""):
        value=data.get("date", date.today().isoformat())
        if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
            raise ValueError("Use a date in YYYY-MM-DD format.")
        today=date.fromisoformat(value)
        if not 1000<=today.year<=9998:
            raise ValueError("Select a calendar year from 1000 to 9998.")
        period=default or data.get("period")
        template=data.get("template","")
        carry=data.get("carry",period=="day" and today==date.today())
        if not isinstance(template,str) or len(template)>60000 or "\x00" in template or type(carry)!=bool:
            raise ValueError("Invalid journal template or rollover setting.")
        return {"path":self.open(period,today,template=template,carry=carry)}

    @staticmethod
    def _unfinished(path):
        if path.stat().st_size>4*1024**2:
            raise ValueError("Previous note too large to carry tasks. Turn off rollover.")
        from .storage import split_meta
        text,_=split_meta(path.read_text(encoding="utf-8"))
        tasks=[]
        fence=None
        for line in text.splitlines():
            if fence:
                if re.fullmatch(r" {0,3}"+re.escape(fence[0])+"{"+str(len(fence))+",} *",line):
                    fence=None
            elif match:=re.match(r" {0,3}(`{3,}|~{3,})",line):
                fence=match[1]
            elif re.match(r"^- \[ \] +\S",line):
                tasks.append(line.rstrip())
        return tasks

    def open(self, period: str, today: date, *, template="",carry=False) -> str:
        year,number,_=today.isocalendar()
        week=f"{year}-W{number:02d}"
        monday=today-timedelta(days=today.weekday())
        month=today.isoformat()[:7]
        day=today.isoformat()
        if period=="week":
            folder,key="Weekly",week
            body=f"\n{monday.isoformat()} to {(monday+timedelta(days=6)).isoformat()}\n"
        elif period=="month":
            folder,key="Monthly",month
            body=f"\n## {today:%B %Y}\n"
        elif period=="day":
            folder,key="Daily",day+" "+today.strftime("%A")
            body=""
        elif period=="journal":
            folder,key="Journal",day
            body="\n## Reflections\n\n## Highlights\n\n## Tomorrow\n"
        else:
            raise ValueError("Unknown note period")
        directory=self.root/folder
        if directory.is_symlink():
            raise ValueError("Periodic notes require a local vault folder")
        directory.mkdir(exist_ok=True)
        note=directory/(key+".md")
        if period=="day" and not note.exists():
            # Keep the same date across changes to the system language.
            matching=sorted(item for item in directory.glob(day+" *.md") if item.is_file() and not item.is_symlink())
            if matching:
                note=matching[0]
        if note.is_symlink() or (note.exists() and not note.is_file()):
            raise ValueError("The periodic note path is occupied")
        if not note.exists():
            tasks=[]
            if period=="day" and carry:
                older=[path for path in directory.glob("*.md")
                       if not path.is_symlink() and path.is_file() and path.name[:10]<day
                       and re.match(r"^\d{4}-\d{2}-\d{2}(?: |\.md$)",path.name)]
                if older:
                    tasks=self._unfinished(max(older,key=lambda f:f.name))
            if template:
                fields={"date":day,"title":key,"week":week,"month":month,"monday":monday.isoformat(),
                        "sunday":(monday+timedelta(days=6)).isoformat()}
                body=re.sub(r"\{\{(date|title|week|month|monday|sunday)\}\}",lambda m:fields[m[1]],template)
            content=key+"\n"+"".join(task+"\n" for task in tasks)+body
            if len(content.encode())>1024*1024:
                raise ValueError("Calendar note too large. Reduce the template or disable rollover.")
            with tempfile.NamedTemporaryFile(dir=directory,prefix=".period-",mode="w",encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                try:
                    os.link(stream.name,note)
                except FileExistsError:
                    if note.is_symlink() or not note.is_file():
                        raise ValueError("The periodic note path is occupied") from None
        return note.relative_to(self.root).as_posix()
