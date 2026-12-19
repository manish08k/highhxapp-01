"""Bounded, credential-free page reads. Pin each redirect to a validated address."""
import http.client
import ipaddress
import re
import socket
import ssl
from html.parser import HTMLParser
from threading import BoundedSemaphore
from time import monotonic
from urllib.parse import quote, urlsplit, urljoin

_slots=BoundedSemaphore(6)


def addresses(url,local=False,preview=False):
    if not isinstance(url,str) or not 1<=len(url)<=4096 or re.search(r'[\x00-\x20\\]',url):
        raise ValueError("Invalid page address.")
    try:
        parts=urlsplit(url)
        port=parts.port or (443 if parts.scheme=="https" else 80)
        if parts.scheme not in ("http","https") or not parts.hostname or parts.username is not None or "%" in parts.hostname:
            raise ValueError
        if preview and (port!=(443 if parts.scheme=="https" else 80) or parts.port==0):
            raise ValueError
        host=parts.hostname.encode("idna").decode("ascii")
        records=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    except (UnicodeError,OSError,ValueError):
        raise ValueError("Invalid or unreachable website.") from None
    for record in records:
        address=ipaddress.ip_address(record[4][0])
        if not local and (not address.is_global or address.is_multicast or address.is_reserved
                          or getattr(address,"ipv4_mapped",None) or getattr(address,"sixtofour",None)
                          or getattr(address,"teredo",None)):
            raise ValueError("Only public websites are available.")
    return parts,host,port,records


def read(url,limit,*,local=False,preview=False):
    if not _slots.acquire(False):
        raise ValueError("Too many simultaneous page reads. Try again shortly.")
    try:
        deadline=monotonic()+15
        for redirect in range(6):
            parts,host,port,records=addresses(url,local,preview)
            connection=http.client.HTTPConnection(host,port)
            try:
                for family,kind,protocol,_,address in records:
                    if monotonic()>=deadline:raise TimeoutError
                    sock=socket.socket(family,kind,protocol)
                    try:
                        sock.settimeout(min(5,deadline-monotonic()))
                        sock.connect(address)
                        if parts.scheme=="https":
                            sock=ssl.create_default_context().wrap_socket(sock,server_hostname=host)
                        connection.sock=sock
                        break
                    except OSError:
                        sock.close()
                if not connection.sock:raise OSError
                path=quote(parts.path or "/",safe="/!$&'()*+,;=:@%~-")
                if parts.query:path+="?"+quote(parts.query,safe="/?!$&'()*+,;=:@%~-")
                connection.request("GET",path,headers={"User-Agent":"HIGHHXAPP/1","Connection":"close"})
                with connection.getresponse() as response:
                    if response.status in (301,302,303,307,308) and response.getheader("Location"):
                        target=urljoin(url,response.getheader("Location"))
                        if parts.scheme=="https" and urlsplit(target).scheme!="https":
                            raise ValueError("Insecure redirect.")
                        url=target
                        continue
                    if not 200<=response.status<300:
                        raise ValueError("Website returned HTTP "+str(response.status))
                    if preview and response.headers.get_content_type() not in ("text/html","application/xhtml+xml"):
                        raise ValueError("This link has no HTML preview.")
                    data=bytearray()
                    while len(data)<limit:
                        if monotonic()>=deadline:raise TimeoutError
                        chunk=response.read1(min(limit-len(data),65536))
                        if not chunk:break
                        data.extend(chunk)
                    charset=response.headers.get_content_charset()
                    meta=re.search(rb'charset=["\x27]?([\w-]+)',data[:3000],re.I)
                    if meta:charset=meta[1].decode('ascii')
                    try:return url,data.decode(charset or "utf-8","replace")
                    except (LookupError,UnicodeError):return url,data.decode("utf-8","replace")
            finally:
                connection.close()
        raise ValueError("Too many website redirects.")
    except (OSError,http.client.HTTPException,UnicodeError):
        raise ValueError("Unable to read this website.") from None
    finally:
        _slots.release()


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields={}
        self.title=""
        self.active=False

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="title":self.active=True
        if tag=="meta":
            key=(attrs.get("property") or attrs.get("name") or "").lower()
            if key in ("og:title","og:description","description","og:site_name"):
                self.fields.setdefault(key,(attrs.get("content") or "")[:400])

    def handle_endtag(self,tag):
        if tag=="title":self.active=False

    def handle_data(self,data):
        if self.active:self.title=(self.title+data)[:200]


def preview(url):
    final,body=read(url,300000,preview=True)
    parser=Metadata()
    parser.feed(body)
    parser.close()
    fields=parser.fields
    return dict(site=urlsplit(final).hostname,title=(fields.get("og:title") or parser.title).strip()[:200],
                description=(fields.get("og:description") or fields.get("description") or "").strip()[:350])
