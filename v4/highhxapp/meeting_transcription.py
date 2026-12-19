"""Offline owner-initiated speech recognition. No model downloads or network calls."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import monotonic,time
import wave

from . import recording_library


SCHEMA=(
    """CREATE TABLE local_captions(recording TEXT PRIMARY KEY REFERENCES local_recordings(id)
       ON DELETE CASCADE,job TEXT NOT NULL,created REAL NOT NULL,language TEXT NOT NULL,vtt TEXT NOT NULL)""",
)


def engines():
    model=Path(os.environ.get("HIGHHX_WHISPER_MODEL",""))
    whisper=shutil.which(os.environ.get("HIGHHX_WHISPER_CLI","whisper-cli"))
    if not model.is_absolute() or model.is_symlink() or not model.is_file() or not whisper:
        raise ValueError("Configure HIGHHX_WHISPER_MODEL and install whisper-cli for offline captions.")
    ffmpeg=shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            import imageio_ffmpeg
            ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError,RuntimeError):
            raise ValueError("Install FFmpeg or imageio-ffmpeg.") from None
    return ffmpeg,whisper,model


def run(context,args,timeout,output,limit):
    start=monotonic()
    with subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as child:
        try:
            while child.poll() is None:
                context.checkpoint()
                if monotonic()-start>timeout or (output.exists() and output.stat().st_size>limit):
                    raise ValueError("Transcription exceeded its resource limit.")
                try:
                    child.wait(timeout=.3)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    context.checkpoint()
    if child.returncode or not output.is_file() or not 0<output.stat().st_size<=limit:
        raise ValueError("Local conversion or speech recognition failed. Check the recording and model.")


def transcribe(context,store,payload):
    key=payload.get("id")
    room=payload.get("room")
    language=payload.get("language","en")
    translate=payload.get("translate",False)
    if (not isinstance(language,str) or not re.fullmatch("auto|[a-z]{2,3}",language)
            or type(translate) is not bool or not isinstance(key,str) or not isinstance(room,str)):
        raise ValueError("Invalid transcription request.")
    ffmpeg,whisper,model=engines()
    context.progress("Verifying local recording",2)
    source,digest=recording_library.lookup(store,room,key)
    recording_library.manage(store,dict(action="verify",room=room,id=key))
    with tempfile.TemporaryDirectory(prefix="highhx-captions-") as folder:
        wav=Path(folder)/"audio.wav"
        vtt=Path(folder)/"captions.vtt"
        context.progress("Preparing audio locally",10)
        run(context,[ffmpeg,"-nostdin","-v","error","-protocol_whitelist","file",
                     "-format_whitelist","mov,matroska,webm","-threads","2","-i",str(source),
                     "-t","7201","-map","0:a:0","-vn","-ar","16000","-ac","1","-c:a","pcm_s16le",str(wav)],
            900,wav,240*1024**2)
        with wave.open(str(wav),"rb") as audio:
            if audio.getnframes()>7200*16000:
                raise ValueError("Choose a recording up to two hours long.")
        context.progress("Recognizing speech on this device",25)
        run(context,[whisper,"-m",str(model),"-t","2","-ng","-l",language,
                     *(["-tr"] if translate else []),"-ovtt","-of",str(vtt.with_suffix("")),"-f",str(wav)],
            7200,vtt,800000)
        body=vtt.read_text(encoding="utf-8-sig")
        if not body.startswith("WEBVTT") or "-->" not in body or len(body)>200000:
            raise ValueError("No usable timed captions. Check audio and language, or split the recording.")
        context.progress("Saving private captions",95)
        with store.db.transaction() as db:
            if not db.execute("""SELECT 1 FROM local_recordings WHERE room=? AND id=? AND digest=?
                    AND deleted=0 AND (expires IS NULL OR expires>?)""",(room,key,digest,time())).fetchone():
                raise ValueError("Recording was removed or expired during transcription.")
            context.checkpoint()
            db.execute("INSERT OR REPLACE INTO local_captions VALUES(?,?,?,?,?)",
                       (key,context.key,time(),"en" if translate else language,body))
    return {"recording":key}
