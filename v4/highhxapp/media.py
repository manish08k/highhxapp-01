"""Bounded offline still image encoding. Originals are never overwritten."""
import argparse
import zipfile
from contextlib import nullcontext
from .image_operations import transform, quality_stats, favicon, animated
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore

CAPACITY = BoundedSemaphore(2)


def encode(path, *, quality=82, size=4096, target=None, fmt="WEBP", lossless=False, analyze=False, min_psnr=None, max_mp=16, palette=0, **transforms):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError("Install the media extra to compress images.") from exc
    if fmt not in ("PNG","WEBP","JPEG","AVIF","TIFF","BMP") or type(quality) is not int or not 1 <= quality <= 100:
        raise ValueError("Invalid format or quality.")
    if type(size) is not int or not 1 <= size <= 8192 or type(lossless) is not bool:
        raise ValueError("Invalid dimension or lossless flag.")
    if target is not None and (type(target) is not int or target < 1):
        raise ValueError("Choose a positive target in bytes.")
    if type(palette)!=int or (palette and (fmt!="PNG" or not 2<=palette<=256 or lossless)):
        raise ValueError("Palette reduction requires PNG, 2–256 colors and lossless disabled.")
    if fmt=="BMP" and transforms.get("profile","strip")!="strip":
        raise ValueError("BMP output requires stripping ICC profiles.")
    if lossless and fmt not in ("PNG","WEBP","TIFF","BMP"):
        raise ValueError("Use PNG, WebP, TIFF or BMP for lossless encoding.")
    if min_psnr is not None and (type(min_psnr) not in (int,float) or not 10<=min_psnr<=80):
        raise ValueError("Choose a PSNR threshold between 10 and 80 dB.")
    if type(max_mp) is not int or not 1<=max_mp<=16:
        raise ValueError("Choose a decode limit of 1–16 megapixels.")
    with CAPACITY, path.open("rb") as source:
        raw = source.read(32*1024**2+1)
        if len(raw)>32*1024**2:
            raise ValueError("Input exceeds 32 MiB.")
        formats=["PNG","JPEG","WEBP","GIF","BMP","TIFF"]
        if path.suffix.lower() in (".heic",".heif"):
            try:
                import pillow_heif
            except ImportError as exc:
                raise ValueError("Install pillow-heif for HEIC decoding.") from exc
            pillow_heif.register_heif_opener()
            formats.append("HEIF")
        if "AVIF" in Image.registered_extensions().values():
            formats.append("AVIF")
        with Image.open(BytesIO(raw), formats=formats) as im:
            if im.width*im.height>max_mp*1000000 or getattr(im,"n_frames",1)!=1:
                raise ValueError(f"Choose a single frame up to {max_mp} megapixels.")
            image = ImageOps.exif_transpose(im)
            alpha = "A" in image.getbands() or "transparency" in image.info
            if (alpha or transforms.get("effect") in ("green-key","white-key")) and fmt in ("JPEG","BMP"):
                raise ValueError("Choose an alpha-compatible format.")
            image = image.convert("RGBA" if alpha else "RGB")
            if transforms.get("profile","strip")!="strip" and im.mode=="CMYK":
                raise ValueError("Convert CMYK inputs to RGB before preserving profiles.")
            image=transform(image,size=size,**transforms)
            low, high, best = 1, quality, None
            best_quality=None
            measured={}
            fixed=lossless or fmt in ("PNG","TIFF","BMP")
            auto=min_psnr is not None and not fixed
            output=image
            if palette:
                if image.mode=="RGBA":
                    raise ValueError("Use true-color PNG for images with transparency.")
                output=image.quantize(colors=palette,method=Image.Quantize.MEDIANCUT)
            kwargs={}
            if fmt=="TIFF":
                kwargs["compression"]="tiff_adobe_deflate"
            if "icc_profile" in image.info:
                kwargs["icc_profile"]=image.info["icc_profile"]
            while low<=high:
                q = (low+high)//2 if target or auto else high
                out = BytesIO()
                if fixed and fmt!="WEBP":
                    output.save(out,format=fmt,optimize=True,**kwargs)
                else:
                    output.save(out,format=fmt,quality=q,optimize=True,lossless=lossless,exact=True,**kwargs)
                if target and out.tell()>target:
                    high=q-1
                elif auto:
                    stats=quality_stats(image,out.getvalue())
                    if stats["identical_pixels"] or stats["rgba_psnr_db"]>=min_psnr:
                        best,best_quality,measured=out.getvalue(),q,stats
                        high=q-1
                    else:
                        low=q+1
                else:
                    best=out.getvalue()
                    best_quality=q
                    low=q+1
                if fixed:
                    break
            if best is None:
                raise ValueError("No encoding found within the byte and quality constraints.")
            if (analyze or min_psnr is not None) and not measured:
                measured=quality_stats(image,best)
            if min_psnr is not None and not measured["identical_pixels"] and measured["rgba_psnr_db"]<min_psnr:
                raise ValueError("Quality threshold not reached.")
            return best, {"quality":None if fixed else best_quality,"sha256":sha256(raw).hexdigest(),"input":len(raw),"output":len(best),
                          "width":image.width,"height":image.height,
                          **measured}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--quality",type=int,default=82)
    parser.add_argument("--size",type=int,default=4096)
    parser.add_argument("--target",type=int)
    parser.add_argument("--max-mp",type=int,default=16,help="Maximum decoded still image megapixels per worker")
    parser.add_argument("--min-psnr",type=float,help="Find a lower quality setting meeting this RGBA PSNR in dB")
    parser.add_argument("--fmt",default="WEBP",choices=["PNG","WEBP","JPEG","AVIF","TIFF","BMP"])
    parser.add_argument("--lossless",action="store_true")
    parser.add_argument("--crop",type=int,nargs=4,metavar=("LEFT","TOP","RIGHT","BOTTOM"))
    parser.add_argument("--rotate",type=int,choices=(0,90,180,270),default=0)
    parser.add_argument("--flip",choices=("horizontal","vertical"))
    parser.add_argument("--effect",choices=("grayscale","enhance","vivid","denoise","equalize","blur","sharpen","white-key","green-key"))
    parser.add_argument("--profile",choices=("strip","keep","srgb"),default="strip")
    parser.add_argument("--watermark")
    parser.add_argument("--watermark-position",default="bottom-right",choices=["top-left","top-right","center","bottom-left","bottom-right"])
    parser.add_argument("--watermark-opacity",type=int,default=100)
    parser.add_argument("--palette",type=int,default=0,help="Reduce opaque PNG to 2–256 colors")
    parser.add_argument("--analyze",action="store_true")
    parser.add_argument("--responsive",type=int,nargs="+")
    parser.add_argument("--favicon",action="store_true")
    parser.add_argument("--optimize-gif",action="store_true")
    parser.add_argument("--zip",action="store_true")
    options=vars(parser.parse_args())
    src=options.pop("source").resolve()
    dest=options.pop("destination").resolve()
    if dest.is_relative_to(src):
        parser.error("Choose an output directory outside the source.")
    if not src.exists():
        parser.error("Source does not exist.")
    files=src.rglob("*") if src.is_dir() else [src]
    sizes=options.pop("responsive") or [options["size"]]
    icons=options.pop("favicon")
    gifs=options.pop("optimize_gif")
    archive=options.pop("zip")
    failures=0
    seen={}
    with zipfile.ZipFile(dest,"x") if archive else nullcontext() as bundle:
        def save(name,body):
            if bundle:
                bundle.writestr(name.as_posix(),body)
            else:
                output=dest/name
                if not output.resolve().is_relative_to(dest):
                    raise ValueError("Output escaped destination.")
                output.parent.mkdir(parents=True,exist_ok=True)
                with output.open("xb") as stream:
                    stream.write(body)
        for file in files:
            if file.is_symlink() or not file.is_file() or file.suffix.lower() not in (".png",".jpg",".jpeg",".avif",".bmp",".gif",".webp",".tif",".tiff",".heic",".heif"):
                continue
            relative=file.relative_to(src) if src.is_dir() else Path(file.name)
            try:
                if gifs and file.suffix.lower()==".gif":
                    if file.stat().st_size>32*1024**2:
                        raise ValueError("Input exceeds 32 MiB.")
                    result=animated(file.read_bytes())
                    save(relative,result)
                    print(relative,len(result))
                    continue
                for size in sorted(set(sizes),reverse=True):
                    options["size"]=size
                    body,stats=encode(file,**options)
                    prior=seen.setdefault(stats["sha256"],relative)
                    if prior!=relative:
                        stats["duplicate_of"]=str(prior)
                    suffix=f"-{size}" if len(sizes)>1 else ""
                    output=relative.parent/(relative.name+suffix+"."+options["fmt"].lower())
                    save(output,body)
                    print(output,stats)
                    if icons and size==max(sizes):
                        save(relative.parent/(relative.name+".ico"),favicon(body))
            except (OSError,ValueError,KeyError) as exc:
                failures+=1
                print(relative,exc)
    raise SystemExit(bool(failures))


if __name__=="__main__":
    main()
