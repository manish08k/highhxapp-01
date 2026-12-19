"""Standalone vault. Only explicit team and authenticated HTTP commands use HTTPS."""
import argparse
import base64
import csv
from http.client import HTTPException
import subprocess
from . import vault_exchange as exchange
import getpass
import warnings
from . import vault_records
import json
import os
from pathlib import Path
import re
import secrets
import string
import sys
import tempfile
import time
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

MAGIC = b"HIGHHX-V1"
LIMIT = 64 * 1024**2


def password(length=28):
    if not 16 <= length <= 256:
        raise ValueError()
    alphabet = string.ascii_letters + string.digits + "-_!$%+."
    return "".join(secrets.choice(alphabet) for _ in range(length))


def passphrase(wordlist):
    raw=read(Path(wordlist))
    if len(raw)>4*1024**2:
        raise ValueError()
    words=sorted({word.lower() for word in raw.decode("ascii").splitlines()
                  if re.fullmatch("[A-Za-z]{3,20}",word)})
    if len(words)<4096:
        raise SystemExit("Provide at least 4096 distinct ASCII words, one per line.")
    return "-".join(secrets.choice(words) for _ in range(9))


def otp_parameters(seed):
    from urllib.parse import urlsplit,parse_qsl
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.twofactor.totp import TOTP
    if not isinstance(seed,str) or not seed or len(seed)>4096:
        raise ValueError()
    options={}
    if seed.lower().startswith("otpauth:"):
        parsed=urlsplit(seed)
        if parsed.netloc.lower()!="totp" or parsed.fragment:
            raise ValueError()
        for name,value in parse_qsl(parsed.query,keep_blank_values=True,strict_parsing=True,max_num_fields=10):
            name=name.lower()
            if name in options or name not in ("issuer","secret","algorithm","period","digits"):
                raise ValueError()
            options[name]=value
        seed=options.get("secret","")
    algorithm=options.get("algorithm","SHA1").upper().replace("-","")
    algorithms={"SHA1":hashes.SHA1,"SHA256":hashes.SHA256,"SHA512":hashes.SHA512}
    digits=options.get("digits","6")
    period=options.get("period","30")
    if algorithm not in algorithms or digits not in ("6","7","8") or not re.fullmatch("[0-9]{1,3}",period):
        raise ValueError()
    period=int(period)
    if not 5<=period<=300:
        raise ValueError()
    value="".join(seed.upper().split()).rstrip("=")
    key=base64.b32decode(value+"="*(-len(value)%8))
    if len(key)<10:
        raise ValueError()
    # Keep compatibility with previously accepted 80-bit enrollment secrets.
    return TOTP(key,int(digits),algorithms[algorithm](),period,enforce_key_length=len(key)>=16),period


def otp(seed, now):
    generator,_=otp_parameters(seed)
    return generator.generate(int(now)).decode("ascii")


def cipher(master, salt):
    key = Argon2id(salt=salt, length=32, iterations=3, lanes=4, memory_cost=65536).derive(master.encode())
    return AESGCM(key)


def seal(data, master):
    payload = json.dumps(data, ensure_ascii=False).encode()
    if len(payload) > LIMIT - 128:
        raise ValueError()
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = MAGIC + salt + nonce
    return header + cipher(master,salt).encrypt(nonce,payload,header)


def unlock(blob, master):
    if not blob.startswith(MAGIC) or not len(MAGIC)+44 <= len(blob) <= LIMIT:
        raise ValueError()
    i = len(MAGIC)
    payload = cipher(master,blob[i:i+16]).decrypt(blob[i+16:i+28],blob[i+28:],blob[:i+28])
    data = json.loads(payload)
    if not isinstance(data,dict) or not isinstance(data.get("items"),dict):
        raise ValueError()
    return data


def write(path, content, replace=False):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(tmp,path)
        else:
            os.link(tmp,path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(tmp).unlink(missing_ok=True)


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError()
    with path.open("rb") as stream:
        return stream.read(LIMIT+1)


def prompt(label):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError()
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        try:
            return getpass.getpass(label+": ")
        except getpass.GetPassWarning:
            raise ValueError() from None


def new_master():
    value = prompt("New master password (16+ characters)")
    if len(value)<16 or value != prompt("Confirm master password"):
        raise ValueError()
    return value


def label(value):
    return json.dumps(value, ensure_ascii=True)


def run(args, path):
    action = args.action
    if action == "init":
        write(path,seal({"items":{}},new_master()))
        return
    if action=="recover-kit":
        records=exchange.unpack(read(Path(args.file)),args.signer,scope="recovery-v1")
        restored={}
        count=exchange.merge(restored,records)
        if prompt(f"Verify the signer independently. Type RECOVER to create a new vault with {count} items")=="RECOVER":
            write(path,seal({"items":restored},new_master()))
        return
    master = prompt("Master password")
    if action == "restore":
        blob = read(Path(args.file))
        unlock(blob,master)
        write(path,blob)
        return
    blob = read(path)
    data = unlock(blob,master)
    items = data["items"]
    def record_disclosure():
        events=data.setdefault("access",[])
        events.append([int(time.time()),action,args.id])
        data["access"]=events[-1000:]
        write(path,seal(data,master),replace=True)
    if action=="access-history":
        for timestamp,operation,key in reversed(data.get("access",[])):
            print(time.ctime(timestamp),label(operation),label(key))
        return
    if action == "backup":
        write(Path(args.file),blob)
        return
    if action.startswith("team-"):
        from .vault_remote import request
        if action=="team-join":
            origin=args.origin.rstrip("/")
            if prompt("Verify the HTTPS origin independently. Type JOIN to redeem a dedicated invitation")!="JOIN":
                return
            identity=request(origin,dict(action="join",invitation=prompt("One-time room invitation"),
                                          name=prompt("Membership display name"),password=prompt("Meeting password (blank if none)")))
            data["remote"]=dict(origin=origin,room=identity["room"],user=identity["user"],token=identity["token"],versions={})
            write(path,seal(data,master),replace=True)
            print("Membership ID",label(identity["user"]))
            return
        remote=data["remote"]
        if action in ("team-enroll","team-login"):
            from .vault_passkeys import authenticate
            try:
                if "user" not in remote:
                    remote["user"]=prompt("Original membership ID")
                if action=="team-enroll":
                    authenticate(remote,True,prompt)
                    write(path,seal(data,master),replace=True)
                    print("Passkey enrolled. Run team-login to sign in.")
                else:
                    authenticate(remote,False,prompt)
                    write(path,seal(data,master),replace=True)
                    print("Passkey session stored in this encrypted vault.")
            except Exception:
                raise SystemExit("Check FIDO2 support, origin, membership, enrollment window and security key.") from None
            return
        if action=="team-device":
            if prompt("Request a new device approval? Type REGISTER to replace the saved package credential")!="REGISTER":
                return
            registered=request(remote["origin"],dict(action="package_register",room=remote["room"],label=args.label),remote["token"])
            if not re.fullmatch("[a-f0-9]{32}",registered["id"]) or not re.fullmatch("[a-zA-Z0-9_-]{43}",registered["credential"]):
                raise ValueError()
            remote.update(deviceCredential=registered["credential"],deviceId=registered["id"])
            write(path,seal(data,master),replace=True)
            print("Verify this ID with the workspace owner within 15 minutes:",registered["id"])
            return
        def send(op,**fields):
            if remote.get("deviceCredential"):
                fields["deviceCredential"]=remote["deviceCredential"]
            return request(remote["origin"],dict(action=op,room=remote["room"],**fields),remote["token"])
        if action in ("team-link","team-receive","team-revoke","team-links"):
            from . import vault_links
            if action=="team-link":
                if items[args.id]["deleted"]:raise ValueError()
                if prompt("Verify team, recipient and signer fingerprints. Type SHARE to send an encrypted item")!="SHARE":
                    return
                record_disclosure()
                print(vault_links.publish(remote,args.team,items[args.id]["versions"][-1],
                                          args.signer,args.recipient,args.minutes))
            elif action=="team-receive":
                records=vault_links.receive(remote,prompt("Transfer reference"),args.signer)
                count=exchange.merge(items,records)
                if prompt(f"Verify the signer independently. Type IMPORT to add {count} items")=="IMPORT":
                    write(path,seal(data,master),replace=True)
            elif action=="team-revoke":
                vault_links.revoke(remote,prompt("Transfer reference to revoke"))
            else:
                for row in vault_links.send(remote,"links",args.team):
                    print(label(vault_links.reference(args.team,row["id"])),time.ctime(row["expires"]))
            return
        if action=="team-list":
            print(label(send("package_list")))
            return
        if not re.fullmatch("[a-f0-9]{32}",args.team):
            raise ValueError()
        team=args.team
        versions=data.setdefault("team_pins",{})
        index=json.dumps([remote["origin"],remote["room"],team])
        pin=versions.get(index,{})
        current=pin.get("revision",remote.get("versions",{}).get(team,0))
        signer=exchange.fingerprint(args.signer)
        if pin and signer!=pin["signer"]:
            print("Previous signer",pin["signer"],"new signer",signer)
            if prompt("Verify the new fingerprint independently. Type ROTATE to trust it")!="ROTATE":
                return
        if action=="team-publish":
            if args.revision<current or args.revision<0:
                raise ValueError()
            selected=[]
            for key in args.item:
                if items[key]["deleted"]:
                    raise ValueError()
                selected.append(items[key]["versions"][-1])
            scope=[remote["origin"],remote["room"],team,args.revision+1]
            if prompt("Confirm team and recipient fingerprints independently. Type PUBLISH to replace the encrypted snapshot")!="PUBLISH":
                return
            payload=exchange.pack(selected,args.signer,args.recipient,scope=scope)
            if len(payload)>750000:
                raise SystemExit("Encrypted package exceeds 750 KB.")
            result=send("package_publish",team=team,revision=args.revision,payload=base64.b64encode(payload).decode())
            if result.get("revision")!=args.revision+1:
                raise ValueError()
        else:
            result=send("package_read",team=team)
            revision=result["revision"]
            if type(revision) is not int or revision<=current:
                raise SystemExit("No newer snapshot available.")
            scope=[remote["origin"],remote["room"],team,revision]
            records=exchange.unpack(base64.b64decode(result["payload"],validate=True),args.signer,scope=scope)
            added=exchange.merge(items,records)
            if prompt(f"Type IMPORT to add {added} items from revision {revision}")!="IMPORT":
                return
        versions[index]=dict(revision=result["revision"],signer=signer)
        write(path,seal(data,master),replace=True)
        print("Snapshot revision",result["revision"])
        return
    if action=="health":
        print(json.dumps(exchange.health(items,Path(args.corpus) if args.corpus else None)))
        return
    if action=="recovery-kit":
        selected=[item["versions"][-1] for item in items.values() if not item["deleted"]]
        exchange.merge({},selected)
        recipient=exchange.fingerprint(args.recipient)
        print("Recovery recipient",recipient)
        if prompt("Anyone with this private key and file can immediately read all active fields. No history or attachments. Type AUTHORIZE")=="AUTHORIZE":
            write(Path(args.file),exchange.pack(selected,args.signer,[recipient],scope="recovery-v1"))
        return
    if action=="share":
        selected=[]
        for key in args.item:
            if items[key]["deleted"]:
                raise ValueError()
            selected.append(items[key]["versions"][-1])
        if prompt("Verify recipient fingerprints independently. Type SHARE to encrypt current fields only")!="SHARE":
            return
        write(Path(args.file),exchange.pack(selected,args.signer,args.recipient))
        return
    if action in ("receive","import-csv","import-bitwarden"):
        source=read(Path(args.file))
        if action=="import-bitwarden":
            records,skipped=exchange.bitwarden(source)
            print(f"Skipped {skipped} unsupported or deleted items. Imports passwords, first URL, folders, notes and secure notes only.")
            print("Excludes passkeys, OTP, attachments, history and custom fields. Retain a protected backup.")
            if not records:
                return
        else:
            records=exchange.unpack(source,args.signer) if action=="receive" else exchange.csv_logins(source)
        added=exchange.merge(items,records)
        if not added:
            print("No new items.")
            return
        if prompt(f"Type IMPORT to add {added} items. CSV imports cover login fields only")!="IMPORT":
            return
    elif action == "rotate":
        master = new_master()
    elif action in ("list","trash","favorites","reuse"):
        query = prompt("Filter (blank for all)").casefold()
        counts = {}
        for item in items.values():
            if not item["deleted"]:
                value = item["versions"][-1]["value"]
                counts[value] = counts.get(value,0)+1
        for key,item in items.items():
            current = item["versions"][-1]
            if item["deleted"] != (action=="trash"):
                continue
            if action=="favorites" and not item["favorite"]:
                continue
            if action=="reuse" and counts[current["value"]]<2:
                continue
            fields = [current[k] for k in ("title","kind","account","folder","tags")]
            if query in " ".join(fields).casefold():
                print(key,label(fields),len(item["versions"]))
        return
    elif action=="add-record":
        current={name:prompt(name) for name in ("title","account","folder","tags")}
        if not current["title"].strip() or any(len(v)>1024 or "\0" in v for v in current.values()):
            raise ValueError()
        current.update(kind=args.kind,**vault_records.collect(prompt,args.kind))
        key=uuid.uuid4().hex
        items[key]={"versions":[current],"deleted":False,"favorite":False,"files":{}}
        write(path,seal(data,master),replace=True)
        print("Item ID",key)
        return
    elif action == "add":
        key = uuid.uuid4().hex
        current = {name:prompt(name) for name in ("title","kind","account","folder","tags")}
        current["value"] = passphrase(args.wordlist) if args.wordlist else password() if args.generate else prompt("Secret")
        if not current["title"] or not current["value"]:
            raise ValueError()
        current["time"] = int(time.time())
        items[key] = {"versions":[current],"deleted":False,"favorite":False,"files":{}}
        print("Item ID",key)
    else:
        item = items[args.id]
        versions = item["versions"]
        current = versions[-1]
        if action=="recover":
            item["deleted"]=False
        elif item["deleted"]:
            raise ValueError()
        elif action=="delete":
            item["deleted"]=True
        elif action=="favorite":
            item["favorite"]=not item["favorite"]
        elif action=="history":
            for index,version in enumerate(versions,1):
                print(index,time.ctime(version["time"]),label(version["title"]))
            print("Attachments",label(list(item["files"])))
            return
        elif action=="revert":
            if not 1<=args.version<=len(versions):
                raise ValueError()
            versions.append(dict(versions[args.version-1],time=int(time.time())))
        elif action=="edit-record":
            if current["kind"] not in vault_records.TYPES:
                raise ValueError()
            versions.append(dict(current,**vault_records.collect(prompt,current["kind"],current)))
        elif action=="update":
            changed=dict(current)
            for name in ("title","kind","account","folder","tags","value"):
                changed[name]=prompt(name+" (blank keeps existing)") or current[name]
            versions.append(dict(changed,time=int(time.time())))
        elif action=="attach":
            file=Path(args.file)
            raw=read(file)
            if len(raw)>8*1024**2 or file.name in item["files"]:
                raise ValueError()
            item["files"][file.name]=base64.b64encode(raw).decode()
        elif action=="extract":
            target=Path(args.file)
            record_disclosure()
            from .vault_session import extract_new
            extract_new(target,item["files"][target.name])
            return
        elif action=="details":
            if prompt("Type SHOW to display current fields including secrets on this terminal")!="SHOW":
                return
            record_disclosure()
            print(label(current))
            return
        elif action in ("reveal","totp"):
            if prompt("Type SHOW to display on this terminal")!="SHOW":
                return
            record_disclosure()
            print(otp(current["value"],time.time()) if action=="totp" else label(current["value"]))
            return
    write(path,seal(data,master),replace=True)


def main():
    from .vault_session import locked
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("--vault",default="personal")
    commands=parser.add_subparsers(dest="action",required=True)
    dev=commands.add_parser("use",help="Authorize one isolated operation on a typed credential")
    dev.add_argument("--seconds",type=int,default=300,help="SSH agent lifetime (30–3600)")
    dev.add_argument("reference",help="Opaque hhvault:// reference copied in Vault")
    dev.add_argument("operation",choices=("run","ssh-load","database","http"))
    dev.add_argument("command",nargs=argparse.REMAINDER,help="Absolute trusted program path and non-secret arguments for run, or path to psql for database")
    browser=commands.add_parser("browser",help="Register or revoke an installed Chromium Vault extension")
    browser.add_argument("browser",choices=("chrome","chromium","edge"))
    browser.add_argument("extension",help="Installed Vault extension ID, or revoke")
    commands.add_parser("desktop",help="Open isolated HIGHHX Vault window")
    commands.add_parser("add-record",help="Create a typed credential using hidden input").add_argument("kind",choices=sorted(vault_records.TYPES))
    commands.add_parser("edit-record",help="Edit typed secret fields").add_argument("id")
    commands.add_parser("access-history",help="Last 1000 local reveal, details, TOTP and extraction attempts")
    for name in "init rotate list trash favorites reuse backup restore add update delete recover favorite history revert attach extract reveal totp details".split():
        cmd=commands.add_parser(name)
        if name in "update delete recover favorite history revert attach extract reveal totp details".split():
            cmd.add_argument("id")
        if name in ("attach","extract","restore","backup"):
            cmd.add_argument("file")
        if name=="add":
            generator=cmd.add_mutually_exclusive_group()
            generator.add_argument("--generate",action="store_true")
            generator.add_argument("--wordlist",help="Generate a nine-word passphrase from a trusted ASCII word list")
        if name=="revert":
            cmd.add_argument("version",type=int)
    for name in ("recovery-kit","recover-kit"):
        kit=commands.add_parser(name)
        kit.add_argument("file")
        kit.add_argument("--signer",required=True)
        if name=="recovery-kit":
            kit.add_argument("--recipient",required=True)
    commands.add_parser("team-join",help="Bind a dedicated HTTPS invitation to this vault").add_argument("origin")
    commands.add_parser("team-enroll",help="Enroll a discoverable FIDO2 security key within five minutes of team-join")
    commands.add_parser("team-login",help="Sign in to the bound team with its FIDO2 security key")
    commands.add_parser("team-list")
    commands.add_parser("team-device",help="Request device approval for encrypted team packages").add_argument("label")
    link=commands.add_parser("team-link")
    link.add_argument("team")
    link.add_argument("id")
    link.add_argument("--signer",required=True)
    link.add_argument("--recipient",required=True)
    link.add_argument("--minutes",type=int,default=60)
    commands.add_parser("team-links").add_argument("team")
    commands.add_parser("team-revoke")
    commands.add_parser("team-receive").add_argument("--signer",required=True)
    for op in ("team-publish","team-import"):
        command=commands.add_parser(op)
        command.add_argument("team")
        command.add_argument("--signer",required=True)
        if op=="team-publish":
            command.add_argument("--revision",required=True,type=int)
            command.add_argument("--item",action="append",required=True)
            command.add_argument("--recipient",action="append",required=True)
    health=commands.add_parser("health")
    health.add_argument("--corpus",help="Local SHA1:count password breach file")
    commands.add_parser("import-bitwarden",help="Local plaintext JSON login and secure note import").add_argument("file")
    commands.add_parser("import-csv").add_argument("file")
    for op in ("share","receive"):
        transfer=commands.add_parser(op)
        transfer.add_argument("file")
        transfer.add_argument("--signer",required=True,help="Verified primary OpenPGP fingerprint")
        if op=="share":
            transfer.add_argument("--recipient",required=True,action="append")
            transfer.add_argument("--item",required=True,action="append")
    args=parser.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]{1,64}",args.vault):
        parser.error("Invalid vault name")
    if args.action=="use":
        from .vault_developer import execute
        if args.operation in ("http","ssh-load") and args.command:raise ValueError()
        if args.operation=="database" and len(args.command)!=1:raise ValueError()
        def confirm(reason):
            print(reason)
            return prompt("Type AUTHORIZE to continue")=="AUTHORIZE"
        try:
            code=execute(args.reference,args.operation,lambda:prompt("Master password"),confirm,
                program=args.command[0] if args.command else "",args=args.command[1:],seconds=args.seconds)
        except Exception:
            raise SystemExit("Credential operation failed or declined.") from None
        if args.operation=="http":
            print("HTTP status",code)
            if not 200<=code<300:raise SystemExit(1)
        elif code:raise SystemExit(1)
        return
    if args.action=="browser":
        from .vault_browser import register
        try:
            if args.extension!="revoke":
                if not re.fullmatch("[a-p]{32}",args.extension):
                    parser.error("Invalid Chromium extension ID")
                subprocess.run([sys.executable,"-I","-c","import highhxapp.vault_browser, tkinter, cryptography"],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
                print("Grant native requests to extension "+args.extension+" only after checking its installed source.")
                if prompt("Type TRUST to register")!="TRUST":
                    raise ValueError()
            register(args.browser,None if args.extension=="revoke" else args.extension)
        except Exception:
            raise SystemExit("Registration declined or unavailable. Install the package with the vault extra and Tk.") from None
        return
    if args.action=="desktop":
        from .vault_desktop import desktop
        desktop(args.vault)
        return
    with locked(args.vault,blocking=True) as path:
        run(args,path)


def cli():
    try:
        main()
    except (HTTPException,csv.Error,subprocess.SubprocessError,InvalidTag,ValueError,RecursionError,KeyError,OSError,EOFError,KeyboardInterrupt,TypeError):
        raise SystemExit("Vault operation failed. Check credentials, item ID, file and permissions.") from None


if __name__=="__main__":
    cli()
