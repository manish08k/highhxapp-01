"""Structured item input inside the standalone vault process."""
import json
import re
import time

# Keep the primary secret in value for existing password health and sharing tools.
TYPES = {
    "application": ("password","application","tenant"),
    "secure-note": ("text",),
    "bank": ("account number","bank","routing","IBAN","SWIFT","holder"),
    "card": ("card number","holder","expiry MM/YY","issuer"),
    "identity": ("document number","document type","legal name","issuer","expiry"),
    "license": ("license key","product","version","registered to","expiry"),
    "api-key": ("key","service","endpoint","scope","expiry"),
    "ssh": ("private key","public key","host","port","passphrase"),
    "database": ("password","engine","host","port","database","TLS mode"),
    "environment": ("value","variable","environment"),
    "server": ("password","hostname","port","protocol"),
    "recovery": ("recovery codes","service"),
    "wifi": ("password","SSID","security"),
    "certificate": ("PEM certificate","domain","issuer","expiry"),
    "custom": ("secret",),
}
MULTILINE={"text","private key","PEM certificate","recovery codes"}


def collect(prompt,kind,previous=None):
    primary,*names=TYPES[kind]
    extra=json.loads(previous["notes"]) if previous else {}
    if not isinstance(extra,dict) or len(extra)>40 or any(
            not isinstance(k,str) or not k.isprintable() or not isinstance(v,str)
            for k,v in extra.items()):
        raise ValueError()
    if kind=="custom":
        names=list(extra)
        while len(names)<40:
            name=prompt("Additional field name or blank to finish")
            if not name:
                break
            if not name.isprintable() or len(name)>64 or name in names or name==primary:
                raise ValueError()
            names.append(name)
    hint=" (blank keeps current)" if previous else ""
    if primary in MULTILINE:
        print("Enter hidden lines. Finish with a line containing only a period.")
        lines=[]
        for _ in range(4096):
            line=prompt(primary)
            if line==".":
                break
            lines.append(line)
        else:
            raise ValueError()
        value="\n".join(lines)
    else:
        value=prompt(primary+hint)
    if not value and previous:
        value=previous["value"]
    if not value.strip() or len(value)>65536 or "\0" in value:
        raise ValueError()
    for name in names:
        entry=prompt(name+hint)
        if entry or name not in extra:
            extra[name]=entry
    if extra.get("port") and (not re.fullmatch("[0-9]{1,5}",extra["port"]) or not 1<=int(extra["port"])<=65535):
        raise ValueError()
    if kind=="card":
        value=re.sub("[ -]","",value)
        if not re.fullmatch("[0-9]{12,19}",value) or not re.fullmatch("(0[1-9]|1[0-2])/[0-9]{2}",extra["expiry MM/YY"]):
            raise ValueError()
    if kind=="environment" and not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*",extra["variable"]):
        raise ValueError()
    notes=json.dumps(extra,ensure_ascii=False)
    if len(notes)>65536:
        raise ValueError()
    return dict(value=value,notes=notes,time=int(time.time()))
