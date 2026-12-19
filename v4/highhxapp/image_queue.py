"""Image batch export through the shared durable job queue."""
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile

from .media import encode
from .media_pack import summary
from .image_operations import favicon


def web_bundle(bundle,manifest,count,sprites):
    """Use the actual encoded widths to avoid duplicate descriptors for small originals."""
    snippets=[]
    css=[]
    for index in range(1,count+1):
        variants={entry["width"]:entry for entry in manifest if entry["file"].startswith(f"image-{index}-")}
        largest=variants[max(variants)]
        srcset=", ".join(f'{variants[w]["file"]} {w}w' for w in sorted(variants))
        snippets.append(f'<img loading="lazy" src="{largest["file"]}" srcset="{srcset}" '
                        f'sizes="(max-width: {largest["width"]}px) 100vw, {largest["width"]}px" '
                        f'width="{largest["width"]}" height="{largest["height"]}" alt="">')
        if sprites:
            css.append(f'.image-{index} {{ display:inline-block; width:128px; height:128px; '
                       f'background: url("sprite.png") no-repeat {-128*(index-1)}px 0; }}')
    bundle.writestr("responsive.html",'<!doctype html><meta charset="utf-8"><title>Responsive images</title>'
                    '<style>img{display:block;max-width:100%;height:auto}</style>\n'+"\n".join(snippets))
    if css:
        bundle.writestr("sprite.css","\n".join(css))


def icon_set(bundle,prefix,body):
    from PIL import Image,ImageOps
    bundle.writestr(prefix+".ico",favicon(body))
    icons=[]
    with Image.open(BytesIO(body)) as im:
        original=im.convert("RGBA")
        for edge in (32,180,192,512):
            image=ImageOps.pad(original,(edge,edge),method=Image.Resampling.LANCZOS,color=(0,0,0,0))
            buf=BytesIO()
            image.save(buf,"PNG",optimize=True)
            file=f"{prefix}-icon-{edge}.png"
            bundle.writestr(file,buf.getvalue())
            icons.append({"src":file,"sizes":f"{edge}x{edge}","type":"image/png"})
    bundle.writestr(prefix+".webmanifest",json.dumps({"icons":icons},indent=2))


def image_batch(context,assets,payload):
    names=payload.get("names")
    sizes=payload.get("sizes")
    options=payload.get("options")
    workers=payload.get("workers",1)
    icons=payload.get("icons",False)
    sprites=payload.get("sprites",False)
    if (type(workers) is not int or workers not in (1,2) or assets.is_symlink() or not isinstance(names,list) or not 1<=len(names)<=20
            or not isinstance(sizes,list) or not 1<=len(sizes)<=8
            or not all(type(n) is int and 1<=n<=8192 for n in sizes)
            or not isinstance(options,dict) or set(options)-{"quality","fmt","max_mp","min_psnr","target","lossless","profile",
                    "crop","rotate","effect","watermark","watermark_opacity","watermark_position","palette","flip"}
            or type(icons) is not bool or type(sprites) is not bool):
        raise ValueError("Invalid image batch options.")
    sizes=sorted(set(sizes),reverse=True)
    dest=assets/("images-"+context.key+".zip")
    if dest.exists():
        if dest.is_symlink() or not dest.is_file():
            raise ValueError("Invalid batch destination.")
        with ZipFile(dest) as archive:
            return summary(dest.name,json.loads(archive.read("manifest.json")),dest.stat().st_size)
    manifest=[]
    hashes={}
    total=len(sizes)*len(names)
    with tempfile.TemporaryDirectory(dir=assets,prefix=".batch-") as folder:
        archive=Path(folder)/"images.zip"
        if sprites:
            from PIL import Image,ImageOps
            sprite=Image.new("RGBA",(128*len(names),128))
        def process(job):
            index,name,size=job
            context.checkpoint()
            if (not isinstance(name,str) or not name or name.startswith(".") or Path(name).name!=name
                    or (assets/name).is_symlink() or not (assets/name).is_file()):
                raise ValueError("Select a regular image attachment.")
            return encode(assets/name,size=size,analyze=True,**options)

        tasks=[(index,name,size) for index,name in enumerate(names) for size in sizes]
        with ZipFile(archive,"x") as bundle, ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0,total,workers):
                batch=tasks[start:start+workers]
                for (index,name,size),(body,stats) in zip(batch,pool.map(process,batch)):
                    context.progress(f"Encoding {len(manifest)+1} of {total}",100*len(manifest)/total)
                    prefix=f"image-{index+1}"
                    output=f"{prefix}-{size}.{options.get('fmt','WEBP').lower()}"
                    bundle.writestr(output,body)
                    original=hashes.setdefault(stats["sha256"],name)
                    entry=dict(stats,source=name,file=output)
                    if name!=original:
                        entry["duplicate_of"]=original
                    if size==sizes[0]:
                        if icons:
                            icon_set(bundle,prefix,body)
                        if sprites:
                            with Image.open(BytesIO(body)) as im:
                                tile=ImageOps.pad(im.convert("RGBA"),(128,128),color=(0,0,0,0))
                                sprite.paste(tile,(128*index,0))
                            entry["sprite"]=[128*index,0,128,128]
                    manifest.append(entry)
                    if archive.stat().st_size>512*1024**2:
                        raise ValueError("Batch exceeds 512 MiB. Split the input set.")
            if sprites:
                out=BytesIO()
                sprite.save(out,"PNG")
                bundle.writestr("sprite.png",out.getvalue())
            web_bundle(bundle,manifest,len(names),sprites)
            bundle.writestr("manifest.json",json.dumps(manifest,indent=2))
        context.checkpoint()
        os.link(archive,dest)
    return summary(dest.name,manifest,dest.stat().st_size)


def preview(assets,payload):
    import base64
    name=payload.get("name")
    options=payload.get("options")
    if (not isinstance(name,str) or not name or name.startswith(".") or Path(name).name!=name
            or assets.is_symlink() or (assets/name).is_symlink() or not (assets/name).is_file()
            or not isinstance(options,dict) or set(options)-{"quality","fmt","max_mp","min_psnr","target","lossless",
                "profile","crop","rotate","effect","watermark","watermark_opacity","watermark_position","palette","flip"}):
        raise ValueError("Select an image and supported options.")
    body,stats=encode(assets/name,size=payload.get("size"),analyze=True,**options)
    from PIL import Image,ImageOps,ExifTags
    def thumb(im):
        im.thumbnail((960,960),Image.Resampling.LANCZOS)
        im=im.convert("RGBA")
        im.info.clear()
        out=BytesIO()
        im.save(out,"PNG")
        return base64.b64encode(out.getvalue()).decode()
    with Image.open(assets/name) as original:
        source=dict(width=original.width,height=original.height,format=original.format,mode=original.mode,icc=None)
        if original.info.get("icc_profile"):
            source["icc"]="Embedded ICC profile"
            try:
                from PIL import ImageCms
                source["icc"]=ImageCms.getProfileName(ImageCms.ImageCmsProfile(BytesIO(original.info["icc_profile"]))).strip()[:150]
            except (ImportError,OSError,ValueError,TypeError):
                pass
        exif={ExifTags.TAGS.get(tag,str(tag)):str(value)[:250] for tag,value in original.getexif().items()
              if not isinstance(value,bytes)}
        tags=original.getexif()
        for group,label,lookup in ((34665,"Camera",ExifTags.TAGS),(34853,"GPS",ExifTags.GPSTAGS)):
            if group in tags:
                for tag,value in tags.get_ifd(group).items():
                    if not isinstance(value,bytes):
                        exif[label+" · "+lookup.get(tag,str(tag))]=str(value)[:250]
        before=thumb(ImageOps.exif_transpose(original))
    with Image.open(BytesIO(body)) as output:
        after=thumb(output)
    return dict(stats=stats,before=before,after=after,exif=exif,source=source)
