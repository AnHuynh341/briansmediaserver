#!/usr/bin/env python3
"""Single low-priority Fedora worker: compatible downloads, HDD only, direct R2."""
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

def call(path, data=None):
    base = os.environ["VIDEO_QUEUE_URL"].rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError("VIDEO_QUEUE_URL must be a trusted HTTPS endpoint")
    request = urllib.request.Request(base+path,
        data=json.dumps(data or {}).encode(), method="POST",
        headers={"Authorization":"Bearer "+os.environ["VIDEO_QUEUE_TOKEN"],"Content-Type":"application/json"})
    with urllib.request.urlopen(request,timeout=60) as r:
        return json.load(r)

def workspace():
    mount = Path(os.environ["VIDEO_WORKER_MOUNT"]).resolve()
    if not mount.is_mount() or mount == Path("/"):
        raise RuntimeError("Configured HDD is not mounted")
    root = Path(os.environ["VIDEO_WORKER_DIR"]).resolve()
    if mount not in root.parents or not root.is_dir() or root.stat().st_dev != mount.stat().st_dev:
        raise RuntimeError("Worker directory must exist on the configured HDD")
    if shutil.disk_usage(root).free < int(os.environ.get("VIDEO_WORKER_MIN_FREE_GB","10"))*1024**3:
        raise RuntimeError("Not enough free HDD space")
    return root

def run(args, cwd, progress=None):
    # All children inherit HDD-based temp/cache locations.
    with subprocess.Popen(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          text=True,errors="replace") as proc:
        last = ""
        sent = 0
        for line in proc.stdout:
            last = line.strip() or last
            if progress and time.monotonic()-sent >= 5:
                progress(last)
                sent = time.monotonic()
        if proc.wait():
            raise RuntimeError(f"{args[0]} failed: {last[:300]}")

def probe(path):
    result = subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format",
                                     "-of","json",str(path)])
    info = json.loads(result)
    video = next(s for s in info["streams"] if s["codec_type"]=="video")
    audio = next(s for s in info["streams"] if s["codec_type"]=="audio")
    return video,audio,float(info["format"]["duration"])

def process(job, root):
    jid = int(job["id"])
    folder = root/str(jid)
    folder.mkdir(mode=0o700,exist_ok=True)
    if folder.is_symlink() or folder.resolve().parent != root:
        raise RuntimeError("Unsafe job directory")
    os.environ.update(TMPDIR=str(folder),XDG_CACHE_HOME=str(root/"cache"))
    tempfile.tempdir = str(folder)
    def progress(stage,detail=""):
        try:
            call(f"/worker/jobs/{jid}/progress",dict(stage=stage,detail=detail))
        except Exception as e:
            print("Progress update unavailable:",e,flush=True)
    def stage(name):
        return lambda line: progress(name,line)
    quality = int(job["quality"])
    if quality not in (360,480,720):
        raise ValueError("Invalid resolution")
    for key in ("channel","video_id"):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}",job[key]):
            raise ValueError("Invalid destination")
    source = job["source_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}",source):
        raise ValueError("Invalid source")
    # Strictly compatible formats; no unconstrained fallback and no video encoding.
    fmt = (f"bv[vcodec^=avc1][height<={quality}][fps<=30]+ba[acodec^=mp4a]/"
           f"b[vcodec^=avc1][acodec^=mp4a][height<={quality}][fps<=30]/"
           f"bv[vcodec^=avc1][height<={quality}]+ba[acodec^=mp4a]/"
           f"b[vcodec^=avc1][acodec^=mp4a][height<={quality}]")
    download = folder/"source.mp4"
    ready = folder/"video.mp4"
    if not ready.exists():
        progress("downloading","Selecting H.264/AAC streams")
        args = ["yt-dlp","--ignore-config","--no-playlist","--no-cache-dir","--newline",
                "--no-overwrites","--concurrent-fragments","1","-f",fmt,
                "--merge-output-format","mp4","--write-thumbnail","--convert-thumbnails","jpg",
                "-o",str(folder/"source.%(ext)s")]
        if job.get("auto_title"):
            args += ["--write-info-json"]
        if job["subtitles"] and job["languages"]:
            args += ["--write-subs","--sub-langs",job["languages"],"--sub-format","vtt"]
        args += ["--","https://www.youtube.com/watch?v="+source]
        run(args,folder,stage("downloading"))
        v,a,duration = probe(download)
        if v.get("codec_name")!="h264" or v.get("pix_fmt")!="yuv420p" or a.get("codec_name")!="aac" or v["height"]>quality:
            raise RuntimeError("No compatible 8-bit H.264/AAC video; encoding disabled")
        progress("remuxing","Stream copy and MP4 faststart — no video encoding")
        temp = folder/"ready.tmp.mp4"
        run(["ffmpeg","-nostdin","-y","-v","error","-i",str(download),"-map","0:v:0",
             "-map","0:a:0","-c","copy","-movflags","+faststart",str(temp)],folder)
        temp.replace(ready)
        download.unlink(missing_ok=True)
    v,a,duration = probe(ready)
    if v.get("codec_name")!="h264" or v.get("pix_fmt")!="yuv420p" or a.get("codec_name")!="aac" or v["height"]>quality:
        raise RuntimeError("Output did not pass compatibility checks")
    thumbnail = folder/"source.jpg"
    if not thumbnail.is_file():
        progress("thumbnail","Extracting one frame")
        run(["ffmpeg","-nostdin","-y","-v","error","-ss",str(min(5,duration/2)),
             "-i",str(ready),"-frames:v","1","-threads","1",str(thumbnail)],folder)
    source_title = ""
    if job.get("auto_title"):
        info_path = folder/"source.info.json"
        if info_path.is_file():
            source_title = str(json.loads(info_path.read_text(encoding="utf-8")).get("title") or "").strip()
        if not source_title:
            # Recovery of an already prepared file without its metadata.
            raw = subprocess.check_output(["yt-dlp","--ignore-config","--no-playlist","--no-cache-dir",
                "--skip-download","--dump-single-json","--","https://www.youtube.com/watch?v="+source],
                cwd=folder)
            source_title = str(json.loads(raw).get("title") or "").strip()
        if not source_title:
            raise RuntimeError("Unable to retrieve original video title")
    remote = os.environ["VIDEO_R2_REMOTE"].rstrip("/")+"/youtube/"+job["channel"]+"/"+job["video_id"]
    tracks = []
    files = [(ready,"video.mp4"),(thumbnail,"thumbnail.jpg")]
    if job["subtitles"]:
        for sub in sorted(folder.glob("source.*.vtt")):
            lang = sub.name[len("source."):-len(".vtt")]
            if re.fullmatch(r"[A-Za-z0-9-]{1,35}",lang):
                tracks.append(lang)
                files.append((sub,lang+".vtt"))
    for local,name in files:
        progress("uploading",name)
        run(["rclone","copyto",str(local),remote+"/"+name,"--immutable","--stats","5s",
             "--stats-one-line","--transfers","1","--s3-upload-concurrency","1",
             "--s3-chunk-size","8M"],folder,stage("uploading"))
        stat = json.loads(subprocess.check_output(["rclone","lsjson","--stat",remote+"/"+name]))
        if stat.get("Size") != local.stat().st_size:
            raise RuntimeError("R2 size verification failed: "+name)
    progress("publishing","Registering catalog metadata")
    call(f"/worker/jobs/{jid}/finish",dict(height=v["height"],duration=duration,tracks=tracks,source_title=source_title))
    # Never remove original user media, only this worker-owned job directory.
    shutil.rmtree(folder)

def heartbeat():
    while True:
        try:
            workspace()
            call("/worker/heartbeat")
        except Exception:
            pass
        time.sleep(15)

def main():
    for command in ("yt-dlp","ffmpeg","ffprobe","rclone"):
        if not shutil.which(command):
            raise RuntimeError("Missing executable: "+command)
    root = workspace()
    lock = open(root/".worker.lock","a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    threading.Thread(target=heartbeat,daemon=True).start()
    while True:
        try:
            workspace()
            response = call("/worker/claim")
            # Clean up a published job even if the final HTTP response was lost.
            for jid in response.get("published_ids", []):
                folder = root/str(int(jid))
                if folder.is_dir() and not folder.is_symlink() and folder.resolve().parent == root:
                    shutil.rmtree(folder)
            job = response.get("job")
            if not job:
                time.sleep(8)
                continue
            try:
                process(job,root)
            except Exception as e:
                print("Job failed:",e,flush=True)
                try:
                    call(f"/worker/jobs/{job['id']}/fail",dict(detail=str(e)[:500]))
                except Exception:
                    # Recover the active job on reconnect; retain temporary files.
                    time.sleep(15)
        except Exception as e:
            print("Worker waiting:",e,flush=True)
            time.sleep(15)

if __name__=="__main__":
    main()
