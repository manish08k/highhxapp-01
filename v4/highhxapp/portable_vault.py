"""Obsidian-compatible Markdown vault archives."""

from base64 import b64decode
from io import BytesIO
from pathlib import Path
import json
import os
import unicodedata
from highhxapp.canvas_store import CanvasStore
import re
import shutil
import tempfile
from urllib.parse import quote, unquote
from zipfile import ZipFile, ZIP_DEFLATED

from highhxapp.markdown_metadata import make_yaml, split_yaml
from highhxapp.storage import split_meta, write_atomic
from highhxapp.vault_backup import VaultBackup

MAX_ARCHIVE=18*1024*1024
MAX_CONTENT=160*1024*1024
MARKDOWN=(".md",".markdown")
LINK=re.compile(r'(?P<image>!?\[(?P<label>[^\]]*)\])\((?P<url>[^\r\n ]+?)\)|(?P<wiki>!?\[\[(?P<target>[^\]\r\n]+)\]\])')
ALLOWED={".png",".jpg",".jpeg",".gif",".webp",".svg",".pdf",".mp4",".mov",".webm",".mp3",".m4a",".wav",".csv",".txt",".xlsx",".docx",".json",".canvas"}


class PortableVault:
    def __init__(self,root):
        self.root=root.resolve()

    def export(self,destination):
        with ZipFile(destination,"w",ZIP_DEFLATED,allowZip64=True) as archive:
            for folder,dirs,names in os.walk(self.root):
                base=Path(folder)
                dirs[:]=[name for name in dirs if not name.startswith(".") and not (base/name).is_symlink()]
                for name in names:
                    path=base/name
                    relative=path.relative_to(self.root)
                    if name.startswith(".") or path.is_symlink() or not path.is_file():continue
                    if path.suffix.lower() in MARKDOWN and relative.parts[0]!="_assets":
                        raw=path.read_text(encoding="utf-8")
                        body,properties=split_meta(raw)
                        _,_,yaml_header=split_yaml(raw)
                        if yaml_header:
                            archive.writestr(relative.as_posix(),yaml_header+body)
                        elif properties:
                            try:clean=make_yaml(body,properties)
                            except ImportError:raise ValueError("Install PyYAML to export note properties as Obsidian frontmatter.") from None
                            archive.writestr(relative.as_posix(),clean)
                        else:archive.write(path,relative.as_posix())
                    elif path.suffix.lower() in ALLOWED:
                        archive.write(path,relative.as_posix())

    def import_archive(self,name,encoded):
        if not isinstance(name,str) or name.startswith("_") or not re.fullmatch(r"[\w][\w .-]{0,80}",name) or name in (".",".."):
            raise ValueError("Enter a new visible folder name for the imported vault.")
        destination=self.root/name
        if destination.exists():raise ValueError("Choose a new folder to preserve existing vault contents.")
        if not isinstance(encoded,str) or len(encoded)>4*((MAX_ARCHIVE+2)//3):
            raise ValueError("Choose a ZIP file up to 18 MiB.")
        raw=b64decode(encoded,validate=True)
        if len(raw)>MAX_ARCHIVE:raise ValueError("Vault ZIP files are limited to 18 MiB.")
        assets=self.root/"_assets";created=[];boards=[];ignored=0;mapping={}
        if assets.is_symlink():raise ValueError("The vault attachment folder must not be a symbolic link.")
        assets.mkdir(exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(dir=self.root,prefix=".highhx-obsidian-") as stage:
                temporary=Path(stage);texts=0;seen=set();attachments={};notes=[];expanded=0
                with ZipFile(BytesIO(raw)) as archive:
                    entries=archive.infolist()
                    if len(entries)>5000:raise ValueError("Import at most 5,000 entries.")
                    for entry in entries:
                        relative=VaultBackup.member(entry)
                        if entry.is_dir() or any(piece.startswith(".") or piece=="__MACOSX" for piece in relative.parts):continue
                        if relative.suffix.lower() not in ALLOWED.union(MARKDOWN):
                            ignored+=1
                            continue
                        if len(relative.parts)>64 or entry.flag_bits&1:
                            raise ValueError("Encrypted or deeply nested archive entries cannot be imported.")
                        original=relative.as_posix()
                        if relative.suffix.lower() in MARKDOWN:
                            parts=[("Notes "+part if part.startswith("_") else part) for part in relative.parts[:-1]]
                            relative=Path(*parts,relative.stem+".md")
                            mapping[original]=relative.as_posix()
                        normalized=unicodedata.normalize("NFC",relative.as_posix()).casefold()
                        if normalized in seen:raise ValueError("The vault contains duplicate filenames.")
                        seen.add(normalized);expanded+=entry.file_size
                        if expanded>MAX_CONTENT or entry.file_size>48*1024*1024:raise ValueError("The expanded import exceeds the size limit.")
                        target=temporary.joinpath(*relative.parts)
                        target.parent.mkdir(parents=True,exist_ok=True)
                        with archive.open(entry) as source,target.open("xb") as output:
                            shutil.copyfileobj(source,output,1024*1024)
                        if relative.suffix.lower() in MARKDOWN:
                            notes.append(target)
                        elif relative.suffix.lower()==".txt" and not any(part.startswith("_") for part in relative.parts[:-1]):
                            texts+=1
                        elif relative.suffix.lower()==".canvas":
                            if entry.file_size>CanvasStore.MAX_BYTES:
                                raise ValueError("Canvas exceeds 8 MiB.")
                            boards.append(target)
                        else:
                            clean=re.sub(r"[^\w.-]+","_",relative.stem).strip("._")[:80] or "attachment"
                            suffix=relative.suffix.lower()
                            with tempfile.NamedTemporaryFile(dir=assets,prefix=".obsidian-import-",delete=False) as staged:
                                file=Path(staged.name)
                            try:
                                shutil.copyfile(target,file)
                                index=1
                                while True:
                                    final=assets/(clean+(f"-{index}" if index>1 else "")+suffix)
                                    try:os.link(file,final);break
                                    except FileExistsError:index+=1
                                attachments[relative.as_posix()]=final.name;created.append(final)
                            finally:file.unlink(missing_ok=True)
                            target.unlink()
                if not notes and not seen:raise ValueError("No supported vault documents were found.")
                by_name={}
                for full,asset in attachments.items():
                    basename=Path(full).name
                    by_name[basename]=None if basename in by_name else asset
                reverse={v:k for k,v in mapping.items()}
                for note in notes:
                    relative=note.relative_to(temporary)
                    content=note.read_text(encoding="utf-8")
                    depth=len(relative.parts)
                    def links(match):
                        if match["target"]:
                            reference=match["target"].split("|",1)[0].split("#",1)[0]
                        else:reference=match["url"].split("#",1)[0]
                        if not reference or reference.startswith(("http://","https://","mailto:","#")):return match[0]
                        decoded=unquote(reference)
                        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:|^//",decoded):return match[0]
                        base=Path(reverse[relative.as_posix()]).parent
                        local=Path(os.path.normpath(base/decoded)).as_posix()
                        plain=decoded.lstrip("/")
                        candidates=(plain,local) if match["target"] else (local,plain)
                        for candidate in candidates:
                            found=mapping.get(candidate) or mapping.get(candidate+".md")
                            if not found:continue
                            if match["target"]:
                                tail=match["target"][len(reference):]
                                if "#" in reference:return match[0]
                                return ("!" if match[0].startswith("!") else "")+"[[/"+name+"/"+found[:-3]+tail+"]]"
                            suffix=match["url"][len(reference):]
                            return match["image"]+"("+quote(os.path.relpath(found,relative.parent))+suffix+")"
                        attachment=attachments.get(local) or attachments.get(decoded) or by_name.get(Path(decoded).name)
                        if not attachment:return match[0]
                        prefix=("!" if match[0].startswith("!") else "")+"["+(match["label"] or "")+"]"
                        return prefix+"("+"../"*depth+"_assets/"+quote(attachment)+")"
                    lines=[];fence=""
                    for line in content.splitlines(keepends=True):
                        marker=re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$",line)
                        if marker:
                            if not fence:fence=marker[1]
                            elif marker[1][0]==fence[0] and len(marker[1])>=len(fence) and not marker[2].strip():fence=""
                        elif not fence:
                            pieces=re.split(r"(`[^`]*`)",line)
                            line="".join(piece if i%2 else LINK.sub(links,piece) for i,piece in enumerate(pieces))
                        lines.append(line)
                    write_atomic(note,"".join(lines))
                store=CanvasStore(self.root)
                for board in boards:
                    document=json.loads(board.read_text(encoding="utf-8-sig"))
                    store.validate(document)
                    for node in document["nodes"]:
                        if node["type"]!="file":continue
                        source=node["file"]
                        if source in attachments:
                            node["file"]="_assets/"+attachments[source]
                        else:
                            node["file"]=name+"/"+mapping.get(source,source)
                    result=store.create(name+" "+board.stem,document)
                    created.append(store.directory/result["name"])
                    board.unlink()
                if destination.exists():raise ValueError("The destination folder was created by another operation.")
                os.rename(temporary,destination)
                return {"folder":name,"notes":len(notes),"texts":texts,"attachments":len(attachments),"canvases":len(boards),"skipped":ignored}
        except BaseException:
            for path in created:path.unlink(missing_ok=True)
            raise
