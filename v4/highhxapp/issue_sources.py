"""Canonical public forge references. Saving an issue makes no network requests."""
import re
from urllib.parse import urlsplit

PATTERNS={
    "github.com":(2,"commit","pull","actions/runs"),
    "gitlab.com":(None,"-/commit","-/merge_requests","-/pipelines"),
    "bitbucket.org":(2,"commits","pull-requests","pipelines/results"),
}


def normalize(values):
    if not isinstance(values,list) or len(values)>30:
        raise ValueError("Use at most 30 development links per issue.")
    links=[]
    for raw in values:
        if not isinstance(raw,str) or not raw.isascii() or not raw.isprintable() or len(raw)>600:
            raise ValueError("Invalid development link.")
        url=urlsplit(raw)
        if url.scheme!="https" or url.netloc not in PATTERNS or url.query or url.fragment:
            raise ValueError("Use a direct HTTPS GitHub, GitLab or Bitbucket URL without credentials, query or fragment.")
        depth,*routes=PATTERNS[url.netloc]
        for i,route in enumerate(routes):
            suffix=r"([a-fA-F0-9]{7,64})" if i==0 else r"([1-9][0-9]{0,18})"
            match=re.fullmatch(r"/(.+)/"+route+"/"+suffix+r"/?",url.path)
            if not match:
                continue
            parts=match[1].split("/")
            if (not 2<=len(parts)<=16 or (depth and len(parts)!=depth)
                    or any(not re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}",p) or p in (".","..","-") for p in parts)):
                raise ValueError("Invalid repository path.")
            links.append("https://"+url.netloc+"/"+match[1]+"/"+route+"/"+match[2])
            break
        else:
            raise ValueError("Link a commit, pull or merge request, or pipeline run.")
    return list(dict.fromkeys(links))
