"""Local-only imports, offline password checks, and signed OpenPGP transfers."""
import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
import time
import uuid
from collections import Counter

MAX_BYTES=16*1024**2


def fingerprint(value):
    if not re.fullmatch(r"[a-fA-F0-9]{40}",value):
        raise ValueError("Use a full OpenPGP primary fingerprint.")
    return value.upper()


def gpg(payload,options):
    binary=shutil.which("gpg")
    if not binary:
        raise SystemExit("GnuPG is required for Vault transfers.")
    if len(payload)>MAX_BYTES:
        raise ValueError()
    proc=subprocess.run([binary,"--no-options","--batch","--no-tty","--disable-dirmngr",
                         "--no-auto-key-retrieve","--max-output",str(MAX_BYTES),"--status-fd","2",
                         "--output","-",*options],input=payload,capture_output=True,timeout=180)
    if proc.returncode or not proc.stdout or len(proc.stdout)>MAX_BYTES:
        raise ValueError()
    return proc.stdout,[line.split()[1:] for line in proc.stderr.decode(errors="replace").splitlines()
                        if line.startswith("[GNUPG:] ")]


def pack(items,signer,recipients,*,scope=None):
    if not 1<=len(recipients)<=50:
        raise ValueError()
    options=["--local-user",fingerprint(signer),"--trust-model","always","--compress-algo","none"]
    for recipient in set(map(fingerprint,recipients)):
        options.extend(["--recipient",recipient])
    payload=json.dumps({"format":"highhx-items-v1","items":items,"scope":scope}).encode()
    result,events=gpg(payload,options+["--sign","--encrypt"])
    if not any(e[0]=="SIG_CREATED" for e in events) or not any(e[0]=="END_ENCRYPTION" for e in events):
        raise ValueError()
    return result


def unpack(payload,expected,*,scope=None):
    signer=fingerprint(expected)
    result,events=gpg(payload,["--decrypt"])
    signatures=[e for e in events if e[0]=="VALIDSIG"]
    if (len(signatures)!=1 or signatures[0][-1]!=signer or
            sum(e[0]=="PLAINTEXT" for e in events)!=1 or
            not any(e[0]=="DECRYPTION_OKAY" for e in events) or
            any(e[0] in {"EXPKEYSIG","EXPSIG","REVKEYSIG","BADSIG","ERRSIG","BADMDC"} for e in events)):
        raise ValueError()
    data=json.loads(result)
    if not isinstance(data,dict) or data.get("format")!="highhx-items-v1" or data.get("scope")!=scope:
        raise ValueError()
    return data.get("items")


def csv_logins(blob):
    if len(blob)>MAX_BYTES:
        raise ValueError()
    reader=csv.DictReader(io.StringIO(blob.decode("utf-8-sig"),newline=""),strict=True)
    results=[]
    headers=[column.strip().lower() for column in reader.fieldnames or []]
    if not headers or len(headers)!=len(set(headers)) or "" in headers:
        raise ValueError()
    for row in reader:
        if None in row or None in row.values():
            raise ValueError()
        normalized={key.lower().strip():v for key,v in row.items()}
        def value(*keys):
            return next((normalized[k] for k in keys if normalized.get(k)),"")
        if value("type") not in ("","login"):
            raise ValueError()
        results.append(dict(title=value("name","title","url","login_uri"),kind="login",
                            account=value("username","login_username"),folder=value("folder","group"),
                            tags=value("tags"),value=value("password","login_password"),
                            url=value("url","login_uri","website"),notes=value("notes","note")))
    return results


def merge(items,records):
    if not isinstance(records,list) or not 1<=len(records)<=10000:
        raise ValueError()
    keys=("title","kind","account","folder","tags","value","url","notes")
    def identity(record):
        return tuple(record.get(k,"") for k in keys)
    seen={identity(item["versions"][-1]) for item in items.values() if not item["deleted"]}
    additions={}
    for record in records:
        if not isinstance(record,dict) or not record.get("title") or not record.get("value"):
            raise ValueError()
        entry=identity(record)
        if not all(isinstance(v,str) and len(v)<=65536 and "\0" not in v for v in entry):
            raise ValueError()
        if entry in seen:
            continue
        seen.add(entry)
        version=dict(zip(keys,entry),time=int(time.time()))
        additions[uuid.uuid4().hex]=dict(versions=[version],deleted=False,favorite=False,files={})
    items.update(additions)
    return len(additions)


def health(items,corpus=None):
    values={key:item["versions"][-1]["value"] for key,item in items.items()
            if not item["deleted"] and item["versions"][-1]["kind"].lower() in
            ("login","password","website","application","web","wifi","database","server")}
    counts=Counter(values.values())
    compromised=set()
    if corpus:
        # SHA-1 is solely an interoperability lookup key for offline Pwned Passwords data.
        hashes={hashlib.sha1(v.encode(),usedforsecurity=False).hexdigest().upper().encode():v
                for v in counts}
        if not corpus.is_file() or corpus.is_symlink():
            raise ValueError()
        with corpus.open("rb") as stream:
            for line in iter(lambda:stream.readline(128),b""):
                digest,sep,count=line.strip().partition(b":")
                if not sep or not count.isdigit() or len(digest)!=40:
                    raise ValueError()
                if digest.upper() in hashes and int(count):
                    compromised.add(hashes[digest.upper()])
    report={}
    for key,value in values.items():
        flags=[]
        if len(value)<14:
            flags.append("short")
        if counts[value]>1:
            flags.append("reused")
        if value in compromised:
            flags.append("breached")
        if flags:
            report[key]=flags
    return {"checked":len(values),"corpus_checked":bool(corpus),"findings":report}


def bitwarden(blob):
    """Import supported unencrypted Bitwarden JSON entries without remote access."""
    if len(blob)>MAX_BYTES:
        raise ValueError()
    def unique(pairs):
        fields=dict(pairs)
        if len(fields)!=len(pairs):
            raise ValueError()
        return fields
    obj=json.loads(blob.decode("utf-8-sig"),object_pairs_hook=unique)
    if not isinstance(obj,dict) or obj.get("encrypted") is not False or not isinstance(obj.get("items"),list):
        raise ValueError()
    folders={}
    for row in obj.get("folders",[]):
        if not isinstance(row,dict) or not isinstance(row.get("id"),str) or row["id"] in folders:
            raise ValueError()
        folders[row["id"]]=row["name"]
    records=[]
    unsupported=0
    for item in obj["items"]:
        if not isinstance(item,dict) or type(item.get("type")) is not int:
            raise ValueError()
        if item.get("deletedDate") or item["type"] not in (1,2):
            unsupported+=1
            continue
        folder=item.get("folderId")
        common=dict(title=item["name"],folder=folders[folder] if folder else "")
        if item["type"]==2:
            records.append(dict(common,kind="secure note",value=item["notes"]))
            continue
        login=item.get("login")
        if not isinstance(login,dict):
            raise ValueError()
        if not login.get("password"):
            unsupported+=1
            continue
        urls=login.get("uris") or []
        if not isinstance(urls,list) or any(not isinstance(u,dict) for u in urls):
            raise ValueError()
        records.append(dict(common,kind="login",account=login.get("username") or "",
                            value=login["password"],notes=item.get("notes") or "",
                            url=next((u["uri"] for u in urls if u.get("uri")),"")))
    return records,unsupported
