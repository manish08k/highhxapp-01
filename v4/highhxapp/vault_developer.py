"""Explicit, local developer operations. Never register these in the general API."""
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
from urllib.parse import urlsplit

from .vault_session import Session,locked

REFERENCE=re.compile(r"hhvault://([a-zA-Z0-9_-]{1,64})/([a-f0-9]{32})")


def reference(vault,item):
    result=f"hhvault://{vault}/{item}"
    if not REFERENCE.fullmatch(result):raise ValueError("Invalid vault reference.")
    return result


def executable(path):
    target=Path(path)
    if not target.is_absolute():raise ValueError("Use an absolute executable path.")
    target=target.resolve(strict=True)
    info=target.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_mode&0o6022 or not os.access(target,os.X_OK)
            or info.st_uid not in (0,os.getuid())):
        raise ValueError("Choose a trusted executable.")
    return str(target)


def fields(row):
    values=json.loads(row.get("notes") or "{}")
    if not isinstance(values,dict) or not all(isinstance(v,str) for v in values.values()):
        raise ValueError("Invalid item fields.")
    return values


def child_environment():
    env={k:os.environ[k] for k in ("LANG","TERM","LC_CTYPE","HOME","USER") if k in os.environ}
    env["PATH"]=os.defpath
    return env


def authorize(session,key,reason,confirm):
    if confirm(reason) is not True:raise ValueError("Not authorized.")
    session.audit(reason.split(" ",1)[0],key)


def use(session,key,action,confirm,*,program="",args=(),seconds=300):
    """Run a scoped operation, returning status only. Confirmation precedes disclosure."""
    item=session.items[key]
    if item["deleted"]:raise ValueError("Item unavailable.")
    row=item["versions"][-1]
    value=row["value"]
    if not value or "\0" in value:raise ValueError("Invalid secret.")
    kind=row.get("kind")
    if action=="ssh-load" and kind=="ssh":
        if type(seconds)!=int or not 30<=seconds<=3600:raise ValueError("Invalid lifetime.")
        agent=os.environ.get("SSH_AUTH_SOCK","")
        if not os.path.isabs(agent):raise ValueError("Start a local SSH agent.")
        info=os.stat(agent)
        if info.st_uid!=os.getuid() or not stat.S_ISSOCK(info.st_mode):raise ValueError("Untrusted agent.")
        from cryptography.hazmat.primitives.serialization import load_ssh_private_key,load_pem_private_key
        from cryptography.hazmat.primitives.serialization import Encoding,PrivateFormat,NoEncryption
        data=value.strip().encode()+b"\n"
        parse=load_ssh_private_key if data.startswith(b"-----BEGIN OPENSSH") else load_pem_private_key
        password=fields(row).get("passphrase","").encode() or None
        private=parse(data,password=password)
        payload=private.private_bytes(Encoding.PEM,PrivateFormat.OpenSSH,NoEncryption())
        tool=executable("/usr/bin/ssh-add")
        authorize(session,key,f"ssh-load into {agent!r} for {seconds} seconds",confirm)
        result=subprocess.run([tool,"-t",str(seconds),"-"],input=payload,
            env={"SSH_AUTH_SOCK":agent,"SSH_ASKPASS_REQUIRE":"never","PATH":os.defpath},
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,check=True)
        return result.returncode
    if action=="http" and kind=="api-key":
        endpoint=fields(row).get("endpoint","")
        parts=urlsplit(endpoint)
        if (parts.scheme!="https" or not parts.hostname or parts.username is not None or parts.fragment
                or parts.query or not re.fullmatch(r"[\x21-\x7e]+",value) or not endpoint.isascii()
                or "\\" in endpoint or not endpoint.isprintable()):
            raise ValueError("Enter a fixed HTTPS API endpoint without parameters.")
        authorize(session,key,f"http GET {endpoint} using this API key as a bearer token",confirm)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        client=http.client.HTTPSConnection(parts.hostname,parts.port or 443,timeout=15,context=context)
        try:
            client.request("GET",parts.path or "/",headers={"Authorization":"Bearer "+value,"Connection":"close"})
            with client.getresponse() as response:
                return response.status
        finally:client.close()
    if action=="database" and kind=="database":
        config=fields(row)
        tool=executable(program)
        if Path(tool).name!="psql" or config.get("engine","").lower() not in ("postgres","postgresql"):
            raise ValueError("Choose PostgreSQL and an absolute path to psql.")
        host=config.get("host","")
        port=config.get("port") or "5432"
        if not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}",host) or not port.isascii() or not port.isdigit() or not 1<=int(port)<=65535:
            raise ValueError("Invalid PostgreSQL host.")
        user,db=row["account"],config.get("database","")
        if not all(re.fullmatch(r"[\w.-]{1,128}",v) for v in (user,db)):
            raise ValueError("Invalid database or account.")
        authorize(session,key,f"database {tool!r} on {host}:{port} with TLS verify-full. The password enters the child environment",confirm)
        env=child_environment()
        env.update(PGHOST=host,PGPORT=port,PGDATABASE=db,PGUSER=user,PGPASSWORD=value,
                   PGSSLMODE="verify-full",PGCONNECT_TIMEOUT="15",PSQL_HISTORY=os.devnull)
        return subprocess.run([tool,"-X","-w"],env=env,close_fds=True).returncode
    if action=="run" and kind=="environment":
        tool=executable(program)
        variable=fields(row).get("variable","")
        if (not re.fullmatch("[A-Z][A-Z0-9_]{0,127}",variable) or
                variable.startswith(("LD_","DYLD_","PYTHON","BASH","GIT_","SSH_","RUBY","PERL","NODE_","JAVA_"))
                or variable in ("PATH","HOME","ENV","SHELL","IFS","USER","LANG","TERM","ZDOTDIR")):
            raise ValueError("Choose a dedicated application environment variable.")
        if not all(isinstance(a,str) and a.isprintable() for a in args):raise ValueError("Invalid arguments.")
        authorize(session,key,f"run {tool!r} with {len(args)} arguments and {variable}. Trust this program and descendants with the secret. Output will be suppressed",confirm)
        env=child_environment()
        env[variable]=value
        return subprocess.run([tool,*args],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,close_fds=True).returncode
    raise ValueError("Choose a compatible typed credential.")


def execute(uri,action,unlock,confirm,**options):
    """Trusted standalone clients supply a password callback and explicit consent callback."""
    match=REFERENCE.fullmatch(uri)
    if not match:raise ValueError("Invalid credential reference.")
    name,key=match.groups()
    with locked(name) as path:
        return use(Session(path,unlock()),key,action,confirm,**options)
