"""Pillow transforms for the local media queue and CLI."""
from io import BytesIO
from math import log10


def transform(image, *, size, crop=None, rotate=0, flip=None, effect=None, watermark=None, profile="strip",
              watermark_position="bottom-right", watermark_opacity=100):
    from PIL import Image,ImageOps,ImageDraw,ImageFont,ImageFilter,ImageEnhance
    if crop is not None:
        if (not isinstance(crop,(list,tuple)) or len(crop)!=4 or not all(type(n) is int for n in crop) or
                not 0<=crop[0]<crop[2]<=image.width or not 0<=crop[1]<crop[3]<=image.height):
            raise ValueError("Crop rectangle outside image.")
        image=image.crop(tuple(crop))
    if type(rotate)!=int or rotate not in (0,90,180,270) or flip not in (None,"horizontal","vertical"):
        raise ValueError("Invalid rotation or flip.")
    if rotate:
        image=image.rotate(-rotate,expand=True)
    if flip:
        image=ImageOps.mirror(image) if flip=="horizontal" else ImageOps.flip(image)
    image.thumbnail((size,size),Image.Resampling.LANCZOS)
    icc=image.info.get("icc_profile")
    if profile=="srgb" and icc:
        from PIL import ImageCms
        target=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        image=ImageCms.profileToProfile(image,ImageCms.ImageCmsProfile(BytesIO(icc)),target,outputMode=image.mode)
        icc=target.tobytes()
    elif profile not in ("strip","keep","srgb"):
        raise ValueError("Unknown color profile policy.")
    if effect:
        alpha=image.getchannel("A") if "A" in image.getbands() else None
        image=image.convert("RGB")
        if effect in ("white-key","green-key"):
            from PIL import ImageChops
            red,green,blue=image.split()
            if effect=="white-key":
                mask=ImageChops.darker(red,ImageChops.darker(green,blue)).point(
                    lambda v:max(0,min(255,(255-v)*12)))
            else:
                dominance=ImageChops.subtract(green,ImageChops.lighter(red,blue))
                mask=dominance.point(lambda v:max(0,min(255,255-(v-12)*4)))
            alpha=ImageChops.multiply(alpha,mask) if alpha is not None else mask
        elif effect=="grayscale":
            image=ImageOps.grayscale(image).convert("RGB")
        elif effect=="enhance":
            image=ImageEnhance.Contrast(ImageOps.autocontrast(image,cutoff=1)).enhance(1.08)
        elif effect=="denoise":
            image=image.filter(ImageFilter.MedianFilter(3))
        elif effect=="equalize":
            image=ImageOps.equalize(image)
        elif effect=="vivid":
            image=ImageEnhance.Color(image).enhance(1.35)
        elif effect=="sharpen":
            image=image.filter(ImageFilter.UnsharpMask())
        elif effect=="blur":
            image=image.filter(ImageFilter.GaussianBlur(2))
        else:
            raise ValueError("Unknown effect.")
        if alpha is not None:
            image.putalpha(alpha)
    if watermark:
        if not isinstance(watermark,str) or len(watermark)>128 or not watermark.isprintable():
            raise ValueError("Invalid watermark text.")
        if watermark_position not in ("top-left","top-right","center","bottom-left","bottom-right"):
            raise ValueError("Choose a watermark position.")
        if type(watermark_opacity)!=int or not 1<=watermark_opacity<=100:
            raise ValueError("Watermark opacity must be 1–100%.")
        original_mode=image.mode
        canvas=Image.new("RGBA",image.size)
        draw=ImageDraw.Draw(canvas)
        font=ImageFont.load_default(size=max(10,min(image.size)//22))
        left,top,right,bottom=draw.textbbox((0,0),watermark,font=font,stroke_width=1)
        w,h=right-left,bottom-top
        if w+12>image.width or h+12>image.height:
            raise ValueError("Watermark does not fit. Shorten the text or increase the output size.")
        x,y=(image.width-w)//2,(image.height-h)//2
        if watermark_position!="center":
            x=6 if watermark_position.endswith("left") else image.width-w-6
            y=6 if watermark_position.startswith("top") else image.height-h-6
        draw.text((x-left,y-top),watermark,font=font,fill="white",stroke_width=1,stroke_fill="black")
        canvas.putalpha(canvas.getchannel("A").point(lambda v:v*watermark_opacity/100))
        image=Image.alpha_composite(image.convert("RGBA"),canvas).convert(original_mode)
    image.info.clear()
    if profile!="strip" and icc:
        image.info["icc_profile"]=icc
    return image


def quality_stats(image,encoded):
    from PIL import Image,ImageChops,ImageStat
    with Image.open(BytesIO(encoded)) as output:
        diff=ImageChops.difference(image.convert("RGBA"),output.convert("RGBA"))
        mse=sum(ImageStat.Stat(diff).sum2)/(4*image.width*image.height)
        return {"identical_pixels":mse==0,"rgba_psnr_db":round(10*log10(255**2/mse),3) if mse else None}


def favicon(body):
    from PIL import Image,ImageOps
    out=BytesIO()
    with Image.open(BytesIO(body)) as im:
        square=ImageOps.pad(im.convert("RGBA"),(256,256),color=(0,0,0,0))
        square.save(out,format="ICO",sizes=[(s,s) for s in (16,24,32,48,64,128,256)])
    return out.getvalue()


def animated(raw):
    from PIL import Image,ImageSequence
    out=BytesIO()
    with Image.open(BytesIO(raw),formats=["GIF"]) as im:
        if im.width*im.height>16000000:
            raise ValueError("GIF dimensions too large.")
        frames=[]
        durations=[]
        for frame in ImageSequence.Iterator(im):
            if (len(frames)+1)*im.width*im.height>24000000 or len(frames)>=500:
                raise ValueError("GIF frame budget exceeded.")
            durations.append(frame.info.get("duration",0))
            copy=frame.convert("RGBA")
            copy.info.clear()
            frames.append(copy)
        options={"loop":im.info["loop"]} if "loop" in im.info else {}
        frames[0].save(out,format="GIF",save_all=True,append_images=frames[1:],optimize=True,
                       disposal=2,duration=durations,**options)
    return out.getvalue()
