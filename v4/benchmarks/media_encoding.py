"""Compare local encoder settings on the same deterministic RGB input."""
from pathlib import Path
import json
import platform
import random
import statistics
import sys
import tempfile
import time

from PIL import Image, __version__, features

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from highhxapp.media import encode


def run():
    with tempfile.TemporaryDirectory() as temp:
        source=Path(temp)/"texture.png"
        rng=random.Random(43)
        image=Image.new("RGB",(512,512))
        image.putdata([(x//2,y//2,(x+y)//5+rng.randrange(48)) for y in range(512) for x in range(512)])
        image.save(source)
        for fmt,lossless in (("PNG",True),("WEBP",True),("WEBP",False),("JPEG",False),("AVIF",False)):
            if fmt=="AVIF" and "avif" not in features.get_supported():
                print(json.dumps({"format":fmt,"available":False}))
                continue
            samples=[]
            for _ in range(3):
                start=time.perf_counter()
                _,stats=encode(source,fmt=fmt,lossless=lossless,analyze=True)
                samples.append((time.perf_counter()-start)*1000)
            if lossless and not stats["identical_pixels"]:
                raise RuntimeError("Lossless round trip changed pixels")
            print(json.dumps(dict(platform=platform.platform(),pillow=__version__,format=fmt,
                                  lossless=lossless,median_ms=round(statistics.median(samples),2),**stats)))


if __name__=="__main__":
    run()
