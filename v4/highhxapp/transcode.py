"""Offline FFmpeg conversions for local attachments."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

OUTPUTS = {
    "mp4":["-map","0:v:0","-map","0:a:0?","-c:v","libx264","-crf","24",
           "-vf","scale=trunc(iw/2)*2:trunc(ih/2)*2","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart"],
    "webm":["-map","0:v:0","-map","0:a:0?","-c:v","libvpx-vp9","-crf","34","-b:v","0","-c:a","libopus"],
    "mp3":["-map","0:a:0","-c:a","libmp3lame","-b:a","160k"],
    "m4a":["-map","0:a:0","-c:a","aac","-b:a","160k"],
    "flac":["-map","0:a:0","-c:a","flac"],
    "wav":["-map","0:a:0","-c:a","pcm_s16le"],
    "opus":["-map","0:a:0","-c:a","libopus","-b:a","128k"],
    "ogg":["-map","0:a:0","-c:a","libvorbis","-b:a","160k"],
    "vtt":["-map","0:s:0","-c:s","webvtt"],
    "srt":["-map","0:s:0","-c:s","srt"],
}
INPUTS = "mov,matroska,webm,avi,mp3,aac,ogg,flac,wav,mpeg,mpegts"


def convert(context, assets, payload):
    name = payload.get("name")
    fmt = payload.get("format")
    start = payload.get("start",0)
    duration = payload.get("duration",0)
    threads = payload.get("threads",2)
    if (not isinstance(name,str) or not name or name.startswith(".") or Path(name).name!=name
            or not isinstance(fmt,str) or fmt not in OUTPUTS or assets.is_symlink()
            or type(threads) is not int or not 1<=threads<=8
            or any(type(v) not in (int,float) or not 0<=v<=86400 for v in (start,duration))):
        raise ValueError("Invalid media file, trim range or encoding options.")
    source=assets/name
    if source.is_symlink() or not source.is_file() or source.stat().st_size>2**31:
        raise ValueError("Select a local attachment up to 2 GiB.")
    exe=shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg
            exe=imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError,RuntimeError) as exc:
            raise ValueError("Install FFmpeg or the transcode extra.") from exc
    destination=assets/("media-"+context.key+"."+fmt)
    if destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise ValueError("Invalid media destination.")
        return {"name":destination.name,"bytes":destination.stat().st_size}
    with tempfile.TemporaryDirectory(dir=assets,prefix=".encode-") as folder:
        out=Path(folder)/("output."+fmt)
        progress=Path(folder)/"progress"
        args=[exe,"-nostdin","-v","error","-progress",str(progress),"-protocol_whitelist","file",
              "-format_whitelist",INPUTS,"-threads",str(threads),"-filter_threads",str(threads),
              "-ss",str(start),"-i",str(source)]
        if duration:
            args+=["-t",str(duration)]
        args+=["-map_metadata","-1","-map_chapters","-1",*encode_options(payload,fmt),"-threads",str(threads),str(out)]
        context.progress("Encoding "+fmt.upper(),1)
        started=time.monotonic()
        with subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as proc:
            try:
                while proc.poll() is None:
                    context.checkpoint()
                    if time.monotonic()-started>7200 or (out.exists() and out.stat().st_size>2**31):
                        raise ValueError("Encoding exceeded time or size limit.")
                    if progress.exists():
                        with progress.open("rb") as stream:
                            stream.seek(max(0,progress.stat().st_size-4096))
                            values=[v[12:] for v in stream.read().splitlines() if v.startswith(b"out_time_us=") and v[12:].isdigit()]
                        if values:
                            seconds=int(values[-1])/1000000
                            context.progress(f"Encoded {seconds:.1f} seconds",seconds*100/duration if duration else 1)
                    try:
                        proc.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        if proc.returncode or not out.is_file() or not 0<out.stat().st_size<=2**31:
            raise ValueError("Encoding failed. Check the source, track, codec and trim range.")
        context.checkpoint()
        os.link(out,destination)
    return {"name":destination.name,"bytes":destination.stat().st_size}

def inspect_tracks(assets, data):
    import json
    name=data.get("name")
    if (not isinstance(name,str) or not name or name.startswith(".") or Path(name).name!=name
            or assets.is_symlink() or (assets/name).is_symlink() or not (assets/name).is_file()
            or (assets/name).stat().st_size>2**31):
        raise ValueError("Choose a local attachment up to 2 GiB.")
    probe=shutil.which("ffprobe")
    if not probe:
        raise ValueError("Install ffprobe from FFmpeg for stream inspection.")
    try:
        result=subprocess.run([probe,"-v","error","-protocol_whitelist","file","-format_whitelist",INPUTS,
            "-show_entries","format=duration,size,bit_rate,format_name:stream=index,codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels,bit_rate:stream_tags=language",
            "-of","json",str(assets/name)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,timeout=25,check=True)
        if len(result.stdout)>512*1024:
            raise ValueError()
        info=json.loads(result.stdout)
        counters={}
        for track in info.get("streams",[]):
            kind=track.get("codec_type")
            track["number"]=counters[kind]=counters.get(kind,0)+1
        return info
    except (OSError,subprocess.SubprocessError,ValueError):
        raise ValueError("Could not inspect this media file.") from None


def encode_options(payload,fmt):
    args=OUTPUTS[fmt].copy()
    def option(name,default,low,high):
        value=payload.get(name,default)
        if type(value)!=int or not low<=value<=high:
            raise ValueError("Invalid encoding quality or track number.")
        return value
    audio=option("audio_track",1,1,256)
    subtitle=option("subtitle_track",1,1,256)
    video=option("video_track",1,1,256)
    bitrate=option("audio_kbps",160,32,320)
    crf=option("crf",34 if fmt=="webm" else 24,0,51)
    for i,value in enumerate(args):
        if value in ("0:a:0","0:a:0?"):
            args[i]=f"0:a:{audio-1}"+("?" if value.endswith("?") and audio==1 else "")
        elif value=="0:v:0":
            args[i]=f"0:v:{video-1}"
        elif value=="0:s:0":
            args[i]=f"0:s:{subtitle-1}"
        elif value=="-crf":
            args[i+1]=str(crf)
        elif value=="-b:a":
            args[i+1]=f"{bitrate}k"
    if fmt in ("mp4","webm") and "audio_kbps" in payload:
        args.extend(["-b:a",f"{bitrate}k"])
    return args
