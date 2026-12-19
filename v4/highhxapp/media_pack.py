"""Local queue for format-preserving document, vector and animation packaging."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from xml.etree import ElementTree
from zipfile import ZipFile, ZIP_DEFLATED

from .image_operations import animated

SVG = "{http://www.w3.org/2000/svg}"
ELEMENTS = set(("svg g defs symbol use path rect circle ellipse line polyline polygon text tspan "
                "title desc clipPath mask linearGradient radialGradient stop pattern marker").split())


def compact_svg(raw):
    if len(raw)>5*1024**2:
        raise ValueError("SVG files must be 5 MiB or smaller.")
    text=raw.decode("utf-8-sig")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)|<\?xml-stylesheet|\x00", text, re.I):
        raise ValueError("Use standalone SVG without entity or stylesheet declarations.")
    try:
        root=ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid SVG document.") from exc
    if root.tag!=SVG+"svg":
        raise ValueError("Expected an SVG document with an SVG namespace.")
    stack=[(root,0,False)]
    count=0
    while stack:
        node,depth,preserve=stack.pop()
        count+=1
        tag=node.tag.removeprefix(SVG)
        if depth>80 or count>50000 or not node.tag.startswith(SVG) or tag not in ELEMENTS:
            raise ValueError("Use a static SVG with supported shapes, text and gradients.")
        space=node.get("{http://www.w3.org/XML/1998/namespace}space")
        keep=preserve or tag in ("text","tspan","title","desc") or space=="preserve"
        for key,value in node.attrib.items():
            name=key.rsplit("}",1)[-1].lower()
            if (name.startswith("on") or name in ("base","style","src") or
                    (name=="href" and not re.fullmatch(r"#[\w.:-]+",value)) or
                    re.search(r"javascript:|data:|@import|\\|/\*",value,re.I)):
                raise ValueError("External resources, inline styles and active SVG content are unsupported.")
            if re.search(r"url\s*\(",value,re.I) and not re.fullmatch(r"url\(#[\w.:-]+\)",value):
                raise ValueError("Use local SVG fragment references only.")
        if not keep and node.text and not node.text.strip():
            node.text=None
        for child in node:
            if not keep and child.tail and not child.tail.strip():
                child.tail=None
            stack.append((child,depth+1,keep))
    return ElementTree.tostring(root,encoding="utf-8")


def summary(name,manifest,size):
    inputs={}
    for entry in manifest:
        inputs.setdefault(entry["source"],entry["input"])
    return dict(name=name,count=len(manifest),bytes=size,original=sum(inputs.values()),
                encoded=sum(e["output"] for e in manifest),
                duplicates=len({e["source"] for e in manifest if e.get("duplicate_of")}),
                files=[{k:v for k,v in e.items() if k in ("file","source","output","input","width","height","duplicate_of")}
                       for e in manifest])


def package(context,assets,payload):
    names=payload.get("names")
    if (assets.is_symlink() or not isinstance(names,list) or not 1<=len(names)<=20 or
            any(not isinstance(n,str) or not n or n.startswith(".") or Path(n).name!=n for n in names)):
        raise ValueError("Choose 1–20 local documents or animations.")
    dest=assets/("optimized-"+context.key+".zip")
    if dest.is_symlink():
        raise ValueError("Invalid archive path.")
    if dest.is_file():
        with ZipFile(dest) as archive:
            return summary(dest.name,json.loads(archive.read("manifest.json")),dest.stat().st_size)
    manifest=[]
    hashes={}
    with tempfile.TemporaryDirectory(dir=assets,prefix=".package-") as directory:
        path=Path(directory)/"package.zip"
        with ZipFile(path,"x") as archive:
            for index,name in enumerate(names,1):
                context.checkpoint()
                context.progress(f"Optimizing {index} of {len(names)}",100*(index-1)/len(names))
                source=assets/name
                ext=source.suffix.lower()
                if (ext not in (".gif",".svg",".pdf") or source.is_symlink() or not source.is_file()
                        or source.stat().st_size>32*1024**2):
                    raise ValueError("Use regular GIF, SVG or PDF files up to 32 MiB.")
                original=source.read_bytes()
                if ext==".gif":
                    output=animated(original)
                elif ext==".svg":
                    output=compact_svg(original)
                else:
                    from .file_tools import compress_pdf
                    target=Path(directory)/f"document-{index}.pdf"
                    compress_pdf(source,target)
                    if target.stat().st_size>64*1024**2:
                        raise ValueError("Optimized PDF exceeds the output limit.")
                    output=target.read_bytes()
                if not output:
                    raise ValueError("Encoder returned an empty file.")
                file=f"optimized-{index}{ext}"
                digest=sha256(original).hexdigest()
                entry=dict(file=file,source=name,sha256=digest,input=len(original),output=len(output))
                prior=hashes.setdefault(digest,name)
                if prior!=name:
                    entry["duplicate_of"]=prior
                manifest.append(entry)
                archive.writestr(file,output,compress_type=ZIP_DEFLATED)
                if path.stat().st_size>512*1024**2:
                    raise ValueError("Archive exceeds 512 MiB.")
            archive.writestr("manifest.json",json.dumps(manifest,indent=2))
        context.checkpoint()
        os.link(path,dest)
    return summary(dest.name,manifest,dest.stat().st_size)
