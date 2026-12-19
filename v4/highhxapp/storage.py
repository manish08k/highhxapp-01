import hashlib
import json, mimetypes, os, re, shutil, stat, tempfile, time
from pathlib import Path

# ───────────────────────── storage ─────────────────────────
from .markdown_metadata import preserve_yaml, split_yaml

ROOT = Path(os.environ.get("NOTES_DIR", Path.home() / "Notes")).expanduser()
PORT = int(os.environ.get("NOTES_PORT", "8765"))
APP_PORT = 48217  # port the native app uses (must match the Swift source below)
ROOT.mkdir(parents=True, exist_ok=True)
(ROOT / "Inbox").mkdir(exist_ok=True)
ROOT_R = ROOT.resolve()
ASSETS = ROOT / "_assets"
HIST = ROOT / ".history"
TRASH = ROOT / ".trash"
PINS = ROOT / ".jot-pins.json"
TRASH_DAYS = 30
MAX_UPLOAD = 2 * 1024 * 1024 * 1024

_KINDS = {
    "image": "png jpg jpeg gif webp heic heif tif tiff bmp svg avif",
    "video": "mp4 m4v mov webm mkv avi",
    "audio": "mp3 m4a wav aac flac ogg oga aif aiff weba",
    "pdf": "pdf",
    "sheet": "xlsx xlsm csv tsv xls ods numbers",
}
EXT_KIND = {e: k for k, v in _KINDS.items() for e in v.split()}
mimetypes.add_type("video/mp4", ".m4v")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("image/heic", ".heic")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx")


def kind_of(name):
    return EXT_KIND.get(Path(name).suffix.lower().lstrip("."), "file")


def safe(rel):
    p = (ROOT / rel).resolve()
    if p != ROOT_R and ROOT_R not in p.parents:
        raise ValueError("bad path")
    return p


def _public_path(value: str, *, directory: bool = False) -> Path:
    def hidden(parts: tuple[str, ...]) -> bool:
        folders = parts if directory else parts[:-1]
        return (any(part == ".." or part.startswith(".") for part in parts)
                or any(part.startswith("_") for part in folders))

    supplied = Path(value)
    if supplied.is_absolute() or hidden(supplied.parts):
        raise ValueError("Invalid note path")
    path = safe(value)
    if hidden(path.relative_to(ROOT_R).parts):
        raise ValueError("Invalid note path")
    return path


def note_path(value: str) -> Path:
    path = _public_path(value)
    if Path(value).suffix.lower() != ".md" or path.suffix.lower() != ".md":
        raise ValueError("Expected a Markdown note")
    return path


def note_folder(value: str) -> Path:
    path = _public_path(value, directory=True)
    if not path.is_dir():
        raise ValueError("Note folder not found")
    return path


def clean_name(text, fallback="Untitled"):
    line = (text or "").strip().split("\n")[0]
    line = re.sub(r"^#+\s*", "", line)
    line = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", line)
    line = re.sub(r"\s+", " ", line).strip(" .")[:60].strip()
    return line or fallback


def unique(folder: Path, stem: str, ext=".md", ignore: Path = None):
    p = folder / (stem + ext)
    n = 2
    while (p.exists() or p.is_symlink()) and not (ignore is not None and ignore.exists() and p.samefile(ignore)):
        p = folder / f"{stem} {n}{ext}"
        n += 1
    return p


def rel(p: Path):
    return str(p.resolve().relative_to(ROOT_R))


def write_atomic(p: Path, text: str) -> None:
    """Replace a text file using a private, unique temporary file on the same volume."""
    fd, name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            if p.is_file():
                stream_mode = stat.S_IMODE(p.stat().st_mode)
                os.chmod(temporary, stream_mode)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, p)
    finally:
        temporary.unlink(missing_ok=True)


# ---- pins ----
def pins_load():
    try:
        v = json.loads(PINS.read_text(encoding="utf-8"))
        return [x for x in v if isinstance(x, str)]
    except Exception:
        return []


def pins_save(v):
    PINS.write_text(json.dumps(v), encoding="utf-8")


def pins_edit(fn):
    """Apply fn to every pinned path (return None to drop it), keeping pins valid after renames/moves."""
    cur = pins_load()
    new = [y for y in (fn(x) for x in cur) if y]
    if new != cur:
        pins_save(new)


def valid_pins():
    return [p for p in pins_load() if (ROOT / p).is_file()]


# ---- version history ----
def hist_key(relpath):
    return relpath.replace("/", "__")


def snapshot(p: Path, old: str, *, required=False):
    """Keep a copy of the note as it was before this save (at most one every 3 minutes, 50 per note)."""
    if not old.strip() and not required:
        return
    try:
        d = HIST / hist_key(rel(p))
        if HIST.is_symlink() or d.is_symlink():
            raise ValueError("Invalid history directory.")
        d.mkdir(parents=True, exist_ok=True)
        existing = sorted(d.glob("*.md"))
        if existing and not required:
            last = existing[-1]
            if last.is_symlink():raise ValueError("Invalid history record.")
            if time.time() - last.stat().st_mtime < 180 or last.read_text(encoding="utf-8") == old:
                return
        write_atomic(d / (time.strftime("%Y%m%d-%H%M%S") + "-" + str(time.time_ns()) + ".md"),old)
        for f in sorted(d.glob("*.md"))[:-50]:
            f.unlink()
    except Exception:
        if required:raise


def hist_move(old_rel, new_rel):
    a, b = HIST / hist_key(old_rel), HIST / hist_key(new_rel)
    try:
        if a.exists() and not b.exists():
            a.rename(b)
    except Exception:
        pass


def hist_rename_folder(old: str, new: str, notes: list[str]) -> None:
    for relative in notes:
        hist_move(f"{old}/{relative}", f"{new}/{relative}")


# ---- own "Recently Deleted" ----
def duplicate_note(value):
    source=note_path(value)
    original=source.read_text(encoding="utf-8")
    text,props=split_meta(original)
    title,sep,body=text.partition("\n")
    title=(title.strip() or "Untitled")+" (copy)"
    content=join_meta(title+sep+body,props,original=original)
    with tempfile.NamedTemporaryFile(dir=source.parent,prefix=".duplicate-",mode="w",encoding="utf-8") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
        dest=unique(source.parent,clean_name(title))
        os.link(file.name,dest)
    return rel(dest)


def _trash_metadata(tid):
    if not isinstance(tid,str) or not re.fullmatch(r"[\w-]{1,100}",tid):
        raise ValueError("Invalid trash identifier.")
    d=TRASH/tid
    meta=d/"meta.json"
    if TRASH.is_symlink() or d.is_symlink() or meta.is_symlink() or not meta.is_file():
        raise ValueError("Invalid trash entry.")
    data=json.loads(meta.read_text(encoding="utf-8"))
    name=data["name"]
    if (not isinstance(name,str) or not name or name.startswith(".") or Path(name).name!=name
            or data["kind"] not in ("note","folder") or not isinstance(data["from"],str)):
        raise ValueError("Invalid trash metadata.")
    item=d/name
    if item.is_symlink() or (data["kind"]=="note" and (not item.is_file() or item.suffix.lower()!=".md")):
        raise ValueError("Invalid deleted note.")
    if data["kind"]=="folder" and (not item.is_dir() or name.startswith("_")):
        raise ValueError("Invalid deleted folder.")
    return data


def trash_item(p: Path, kind):
    if TRASH.is_symlink() or p.is_symlink() or p.resolve()==ROOT_R:
        raise ValueError("Invalid trash location.")
    TRASH.mkdir(exist_ok=True)
    tid = time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()
    d = TRASH / tid
    d.mkdir()
    parent = "" if p.parent == ROOT else rel(p.parent)
    parent="" if parent=="." else parent
    metadata={"kind":kind,"name":p.name,"from":parent,"ts":time.time(),"root":not parent}
    try:
        write_atomic(d/"meta.json",json.dumps(metadata))
        p.rename(d/p.name)
    except Exception:
        (d/"meta.json").unlink(missing_ok=True)
        d.rmdir()
        raise
    return tid


def trash_list():
    out = []
    if TRASH.exists() and not TRASH.is_symlink():
        for d in TRASH.iterdir():
            try:
                m = _trash_metadata(d.name)
                title = m["name"][:-3] if m["kind"] == "note" and m["name"].endswith(".md") else m["name"]
                count = len(list((d / m["name"]).rglob("*.md"))) if m["kind"] == "folder" else 0
                out.append({"id": d.name, "kind": m["kind"], "title": title, "from": m["from"], "ts": m["ts"],
                            "count": count})
            except Exception:
                continue
    out.sort(key=lambda x: -x["ts"])
    return out


def trash_restore(tid):
    m = _trash_metadata(tid)
    d = TRASH / tid
    item = d / m["name"]
    if m["kind"] == "folder":
        parent = _public_path(m["from"], directory=True) if m["from"] else ROOT
        parent.mkdir(parents=True, exist_ok=True)
        dest = parent / m["name"]
        n = 2
        while dest.exists() or dest.is_symlink():
            dest = parent / f"{m['name']} {n}"
            n += 1
    else:
        parent = _public_path(m["from"],directory=True) if m["from"] else (ROOT if m.get("root") else note_folder("Inbox"))
        parent.mkdir(parents=True, exist_ok=True)
        dest = unique(parent, item.stem)
    item.rename(dest)
    shutil.rmtree(d, ignore_errors=True)
    return rel(dest)


def trash_purge(tid):
    if not re.fullmatch(r"[\w\-]+", tid):
        raise ValueError("bad id")
    _trash_metadata(tid)
    shutil.rmtree(TRASH / tid)


def trash_expire():
    if not TRASH.exists():
        return
    for it in trash_list():
        if time.time() - it["ts"] > TRASH_DAYS * 86400:
            trash_purge(it["id"])


def sweep_empty():
    """Remove notes that were created but never typed in."""
    for f in ROOT.glob("*/*.md"):
        try:
            if f.stat().st_size < 4 and not f.read_text(encoding="utf-8").strip():
                f.unlink()
        except Exception:
            pass


# ---- note index ----
_TAG = re.compile(r"(?<![\w#/&\"'>])#([A-Za-z][\w-]*(?:/[\w-]+)*)")
from collections import OrderedDict
from threading import RLock

_info_cache = OrderedDict()
_info_guard = RLock()
NOTE_WRITES = RLock()
_INFO_LIMIT = 700
_INFO_BYTES = 32 * 1024 * 1024
_info_bytes = 0


_META = re.compile(r"\n*<!--jot (\{.*\})-->\s*$", re.S)
_COVER = re.compile(r"!\[[^\]]*\]\((?:\.\./)*_assets/([^)\s]+)\)")


def split_meta(txt):
    """Read portable YAML frontmatter and legacy note properties."""
    match = _META.search(txt)
    legacy = {}
    if match:
        try:
            value = json.loads(match.group(1))
            if isinstance(value, dict):
                legacy = value
                txt = txt[:match.start()]
        except (ValueError, TypeError):
            pass
    body, properties, header = split_yaml(txt)
    return body, {**properties, **legacy}


def join_meta(body, props, original=None):
    props = {k: v for k, v in props.items() if v not in (None, "", [])}
    if original is not None:
        preserved = preserve_yaml(body, props, original)
        if preserved is not None:
            return preserved
    if not props:
        return body
    return body.rstrip("\n") + "\n\n<!--jot " + json.dumps(props, ensure_ascii=False).replace(">", "\\u003e") + "-->"


def _snippet(body):
    out = []
    for line in body.split("\n")[1:]:
        line = line.strip()
        if not line or _COVER.fullmatch(line) or re.match(r"^\[[^\]]*\]\((?:\.\./)*_assets/", line):
            continue
        line = re.sub(r"[#>*`_~|]|\[\[|\]\]|^[-+] (\[[ xX]\] )?|<[^>]+>", "", line).strip()
        if line:
            out.append(line)
        if sum(len(x) for x in out) > 170:
            break
    return " ".join(out)[:170]


def note_record(f: Path):
    global _info_bytes
    st = f.stat()
    identity = (st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    key = str(f)
    with _info_guard:
        cached = _info_cache.get(key)
        if cached and cached[0] == identity:
            _info_cache.move_to_end(key)
            return cached[1], cached[2], st.st_mtime, cached[3]
    try:
        txt = f.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeError):
        txt = ""
    body, props = split_meta(txt)
    tags = sorted({t.lower() for t in _TAG.findall(body) if not re.fullmatch(r"[0-9a-fA-F]{3,8}", t)})
    for prop in ("tags","highhx_tags"):
        values=props.get(prop,[])
        if isinstance(values,str):
            values=re.split(r"[\s,]+",values)
        if isinstance(values,list):
            tags=sorted(set(tags).union(v.lstrip("#").lower() for v in values if isinstance(v,str)
                                         and re.fullmatch(r"#?[\w/-]{1,80}",v)))
    low = body.lower()
    cv = _COVER.search(body)
    extra = {"bodyHash":hashlib.sha256(body.encode("utf-8")).hexdigest(),"props": props, "snip": _snippet(body), "cover": cv.group(1) if cv else "",
             "created": getattr(st, "st_birthtime", st.st_ctime)}
    weight = max(st.st_size, len(low)*4)
    if weight <= _INFO_BYTES // 4:
        with _info_guard:
            old = _info_cache.pop(key,None)
            if old:
                _info_bytes -= old[4]
            _info_bytes += weight
            _info_cache[key] = (identity, low, tags, extra, weight)
            while len(_info_cache)>_INFO_LIMIT or _info_bytes>_INFO_BYTES:
                _, evicted = _info_cache.popitem(last=False)
                _info_bytes -= evicted[4]
    return low,tags,st.st_mtime,extra


def note_info(f: Path):
    low,tags,modified,_ = note_record(f)
    return low,tags,modified


# ---- database schema per folder (properties, view, sort) ----
SCHEMA = ROOT / ".jot-schema.json"


def schema_load():
    try:
        return json.loads(SCHEMA.read_text(encoding="utf-8"))
    except Exception:
        return {}


def schema_edit(fn):
    with NOTE_WRITES:
        if SCHEMA.is_symlink():
            raise ValueError("The schema must be a local file.")
        try:
            s = json.loads(SCHEMA.read_text(encoding="utf-8"))
        except FileNotFoundError:
            s = {}
        if not isinstance(s,dict):
            raise ValueError("Recover the damaged schema before editing.")
        fn(s)
        write_atomic(SCHEMA, json.dumps(s, ensure_ascii=False, indent=1))
        return s


def vault_folders(directory: Path = ROOT):
    """Yield visible directories in sidebar order without following symlinks."""
    for child in sorted(directory.iterdir(), key=lambda path: path.name.casefold()):
        if not child.name.startswith((".", "_")) and not child.is_symlink() and child.is_dir():
            yield child
            yield from vault_folders(child)


def folder_notes(directory: Path):
    for path in directory.glob("*.md"):
        if not path.name.startswith(".") and not path.is_symlink() and path.is_file():
            yield path


def vault_notes():
    yield from folder_notes(ROOT)
    for directory in vault_folders():
        yield from folder_notes(directory)


def create_vault_folder(name: str, parent: str = "") -> str:
    folder = note_folder(parent)
    new = _public_path((Path(parent) / clean_name(name, "New Folder")).as_posix(), directory=True)
    if new.parent != folder:
        raise ValueError("Invalid folder location")
    new.mkdir(exist_ok=True)
    return rel(new)


def rename_vault_folder(name: str, title: str) -> str:
    folder = note_folder(name)
    old = rel(folder)
    if old in (".", "Inbox", "Daily"):
        raise ValueError("This folder can't be renamed")
    leaf = clean_name(title, folder.name)
    new_name = (Path(old).parent / leaf).as_posix()
    new = _public_path(new_name, directory=True)
    target = folder.with_name(leaf)
    if target == folder:
        return old
    if (new != target and new != folder) or target.is_symlink():
        raise ValueError("Invalid folder location")
    if target.exists() and not target.samefile(folder):
        raise ValueError("A folder with this name already exists")
    history_paths = [path.relative_to(folder).as_posix()
                     for directory in (folder, *vault_folders(folder)) for path in folder_notes(directory)]
    folder.rename(target)
    def replace_prefix(value: str) -> str:
        return new_name + value[len(old):] if value.startswith(old + "/") else value

    pins_edit(replace_prefix)
    hist_rename_folder(old, new_name, history_paths)

    def update_schema(schema: dict) -> None:
        for key in list(schema):
            if key == old or key.startswith(old + "/"):
                schema[new_name + key[len(old):]] = schema.pop(key)

    schema_edit(update_schema)
    return new_name


def tree():
    out = []
    for d in vault_folders():
        notes = []
        for f in folder_notes(d):
            low, tags, mt, ex = note_record(f)
            notes.append({"path": rel(f), "title": f.stem, "mtime": mt, "tags": tags, "text": low,
                          "bodyHash":ex["bodyHash"],"props": ex["props"], "snip": ex["snip"], "cover": ex["cover"], "created": ex["created"]})
        todo = 0
        if d == ROOT / "Daily":  # newest first; badge = to-dos left in the latest daily note
            notes.sort(key=lambda n: n["title"], reverse=True)
            if notes:
                todo = sum(1 for l in notes[0]["text"].split("\n") if re.match(r"^- \[ \] +\S", l))
        else:
            notes.sort(key=lambda n: -n["mtime"])
        out.append({"name": rel(d), "notes": notes, "todo": todo})
    return out



CONFIG = ROOT / ".jot-config.json"
