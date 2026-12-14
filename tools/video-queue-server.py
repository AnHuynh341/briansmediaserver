#!/usr/bin/env python3
"""Private single-worker video queue. Bind to loopback; expose only via HTTPS."""
import datetime as dt
import hmac
import hashlib
import unicodedata
import json
import os
import re
import runpy
import sqlite3
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\Z")
YTID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
ACTIVE = ("queued", "working", "failed")

def youtube_id(url):
    p = urlparse(url)
    if p.scheme != "https" or p.username or p.password or p.port:
        raise ValueError("Use a standard HTTPS YouTube video URL")
    if p.hostname == "youtu.be":
        v = p.path.strip("/")
    elif p.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        v = parse_qs(p.query).get("v", [""])[0] if p.path == "/watch" else (
            p.path.split("/")[-1] if re.fullmatch(r"/(?:shorts|live)/[^/]+", p.path) else "")
    else:
        v = ""
    if not YTID.fullmatch(v):
        raise ValueError("Expected a single YouTube video, not a playlist or channel")
    return v

def channel_slug(name):
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:64].rstrip("-")
    return slug or "channel-" + hashlib.sha256(name.encode()).hexdigest()[:16]

def validate(data):
    source = youtube_id(str(data.get("url", "")))
    channel = str(data.get("channel", "")).strip()
    channel_name = str(data.get("channel_name", "")).strip()
    if not channel and channel_name:
        channel = channel_slug(channel_name)
    # YouTube IDs are case-sensitive; hex preserves them in lowercase-safe paths.
    vid = str(data.get("video_id", "")).strip() or "yt-" + source.encode("ascii").hex()
    if not SLUG.fullmatch(channel) or not SLUG.fullmatch(vid):
        raise ValueError("Select a channel or enter a new channel name")
    auto_title = data.get("auto_title") is True
    title = "" if auto_title else str(data.get("title", "")).strip()
    if (not auto_title and not title) or len(title) > 300 or len(channel_name) > 150:
        raise ValueError("Enter a title (up to 300 characters) or use the original title")
    quality = int(data.get("quality", 720))
    if quality not in (360, 480, 720):
        raise ValueError("Choose 360p, 480p or 720p")
    langs = str(data.get("languages", "en")).strip()
    if len(langs) > 80 or not re.fullmatch(r"[A-Za-z0-9,-]*", langs):
        raise ValueError("Enter subtitle language codes separated by commas")
    return dict(url="https://www.youtube.com/watch?v="+source, source_id=source, channel=channel,
                channel_name=channel_name, video_id=vid, title=title, auto_title=auto_title, quality=quality,
                subtitles=bool(data.get("subtitles", True)), languages=langs)

class Queue:
    def __init__(self, path, catalog):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, data TEXT NOT NULL,
          state TEXT NOT NULL, stage TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
          created REAL NOT NULL, updated REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS worker(id INTEGER PRIMARY KEY CHECK(id=1), seen REAL);
          INSERT OR IGNORE INTO worker VALUES(1,0);""")
        self.catalog = catalog

    def jobs(self):
        return [dict(json.loads(r["data"]), id=r["id"], state=r["state"],
                     stage=r["stage"], detail=r["detail"], created=r["created"], updated=r["updated"])
                for r in self.db.execute("SELECT * FROM jobs ORDER BY id")]

    def get(self, jid):
        return next((j for j in self.jobs() if j["id"] == jid), None)

    def touch(self):
        with self.db:
            self.db.execute("UPDATE worker SET seen=? WHERE id=1", (time.time(),))

    def status(self):
        return dict(jobs=self.jobs(), worker_online=time.time()-self.db.execute(
            "SELECT seen FROM worker WHERE id=1").fetchone()[0] < 45)

    def add(self, raw, exclude=None):
        j = validate(raw)
        catalog = self.catalog["get_catalog"]()
        channels = catalog.get("YOUTUBE_CHANNELS", [])
        group = next((g for g in channels if g["id"] == j["channel"]), None)
        if not group and not j["channel_name"]:
            raise ValueError("Enter a name for the new channel")
        if group and not str(raw.get("channel", "")).strip():
            raise ValueError("A channel with this generated ID exists; select it from the list")
        if group and any(v["id"] == j["video_id"] for v in group.get("videos", [])):
            raise ValueError("Video ID already exists in this channel")
        if any(v.get("youtubeId") == j["source_id"] for g in channels for v in g.get("videos", [])):
            raise ValueError("YouTube video is already published")
        for old in self.jobs():
            if old["id"] == exclude or old["state"] not in ACTIVE:
                continue
            if not group and old["channel"] == j["channel"] and old["channel_name"].casefold() != j["channel_name"].casefold():
                raise ValueError("A different queued channel uses this generated ID")
            if (old["channel"], old["video_id"]) == (j["channel"], j["video_id"]) or old["source_id"] == j["source_id"]:
                raise ValueError("A job already reserves this video ID or YouTube URL")
        if exclude is not None:
            old = self.get(exclude)
            if old and old.get("retried"):
                raise ValueError("A retried job cannot be edited because it may contain prepared media")
        now = time.time()
        with self.db:
            if exclude is None:
                self.db.execute("INSERT INTO jobs(data,state,stage,created,updated) VALUES(?,'queued','queued',?,?)",
                                (json.dumps(j),now,now))
            else:
                self.db.execute("UPDATE jobs SET data=?,updated=? WHERE id=?", (json.dumps(j),now,exclude))
        return self.status()

    def set(self, jid, state, stage, detail=""):
        with self.db:
            self.db.execute("UPDATE jobs SET state=?,stage=?,detail=?,updated=? WHERE id=?",
                            (state,stage,str(detail)[:500],time.time(),jid))

    def claim(self):
        # Single configured workstation, protected by a local process lock.
        # Reclaim its existing job after a restart; never assign a second active job.
        j = next((j for j in self.jobs() if j["state"] == "working"), None)
        if not j:
            j = next((j for j in self.jobs() if j["state"] == "queued"), None)
        if j:
            self.set(j["id"],"working","starting")
            return self.get(j["id"])
        return None

    def finish(self, j, data):
        height = int(data["height"])
        duration = float(data["duration"])
        if not 0 < height <= j["quality"] or not 0 < duration < 864000:
            raise ValueError("Invalid media metadata")
        prefix = "/youtube/"+j["channel"]+"/"+j["video_id"]+"/"
        tracks = []
        for lang in data.get("tracks", []):
            if not isinstance(lang,str) or not re.fullmatch(r"[A-Za-z0-9-]{1,35}", lang):
                raise ValueError("Invalid subtitle language")
            tracks.append(dict(lang=lang,label=lang,path=prefix+lang+".vtt",default=not tracks))
        seconds = int(duration)
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        title = str(data.get("source_title", "")).strip()[:300] if j.get("auto_title") else j["title"]
        if not title:
            raise ValueError("Original video title is unavailable")
        item = dict(id=j["video_id"], title=title, youtubeId=j["source_id"],
                    duration=f"{seconds//60}:{seconds%60:02d}", quality=f"{height}p",
                    videoPath=prefix+"video.mp4", thumbnailPath=prefix+"thumbnail.jpg",
                    subtitles=tracks, updatedAt=stamp)
        # Fresh read right before publication; existing catalog is a shared JSON row.
        catalog = self.catalog["get_catalog"]()
        channels = catalog["YOUTUBE_CHANNELS"]
        group = next((g for g in channels if g["id"] == j["channel"]), None)
        if group is None:
            group = dict(id=j["channel"],name=j["channel_name"],sourceName=j["channel_name"],
                         displayName=j["channel_name"],description="",videos=[])
            channels.append(group)
        existing = next((v for v in group["videos"] if v["id"] == j["video_id"]),None)
        if existing:
            if existing.get("youtubeId") != j["source_id"]:
                raise ValueError("Catalog ID collision; not overwriting existing video")
        else:
            group["videos"].append(item)
            group["updatedAt"] = stamp
            self.catalog["save_catalog"](catalog)
        # Retain resolved title in queue history without altering old job IDs.
        with self.db:
            row = self.db.execute("SELECT data FROM jobs WHERE id=?", (j["id"],)).fetchone()
            payload = json.loads(row["data"])
            payload["title"] = existing["title"] if existing else title
            self.db.execute("UPDATE jobs SET data=?,state='published',stage='published',detail='',updated=? WHERE id=?",
                            (json.dumps(payload),time.time(),j["id"]))

def serve():
    catalog = runpy.run_path(str(ROOT/"video-add"), run_name="queue_catalog")
    origin = os.environ["VIDEO_QUEUE_ORIGIN"].rstrip("/")
    token = os.environ["VIDEO_QUEUE_TOKEN"]
    if len(token) < 32 or not origin.startswith("https://"):
        raise RuntimeError("Set a long worker token and HTTPS site origin")
    admin_id = os.environ["VIDEO_ADMIN_USER_ID"]
    q = Queue(os.environ["VIDEO_QUEUE_DB"],catalog)
    endpoint = catalog["ENDPOINT"]
    project = catalog["PROJECT"]

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, payload=None):
            self.send_response(code)
            if self.headers.get("Origin") == origin:
                self.send_header("Access-Control-Allow-Origin",origin)
                self.send_header("Vary","Origin")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Type","application/json")
            self.end_headers()
            if payload is not None:
                self.wfile.write(json.dumps(payload).encode())

        def do_OPTIONS(self):
            if self.headers.get("Origin") != origin:
                return self.reply(403)
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin",origin)
            self.send_header("Vary","Origin")
            self.send_header("Access-Control-Allow-Methods","GET,POST,PATCH,OPTIONS")
            self.send_header("Access-Control-Allow-Headers","Authorization,Content-Type")
            self.end_headers()

        def admin(self):
            if self.headers.get("Origin") != origin:
                return False
            auth = self.headers.get("Authorization","")
            if not auth.startswith("Bearer "):
                return False
            request = urllib.request.Request(endpoint+"/account",headers={
                "X-Appwrite-Project":project,"X-Appwrite-JWT":auth[7:]})
            try:
                with urllib.request.urlopen(request,timeout=10) as r:
                    user = json.load(r)
                return user.get("$id")==admin_id and user.get("emailVerification") is True
            except Exception:
                return False

        def body(self):
            size = int(self.headers.get("Content-Length","0"))
            if not 0 <= size <= 16000:
                raise ValueError("Request too large")
            value = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(value,dict):
                raise ValueError("Expected JSON object")
            return value

        def route(self):
            path = urlparse(self.path).path.rstrip("/")
            worker = path.startswith("/worker/")
            if worker:
                if not hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+token):
                    return self.reply(401,{"error":"Worker authentication failed"})
                q.touch()
            elif not self.admin():
                return self.reply(403,{"error":"Verified administrator required"})
            method = self.command
            if path == "/jobs" and method == "GET":
                return self.reply(200,q.status())
            if path == "/jobs" and method == "POST":
                return self.reply(201,q.add(self.body()))
            if path == "/worker/heartbeat" and method == "POST":
                return self.reply(200,{"ok":True})
            if path == "/worker/claim" and method == "POST":
                return self.reply(200,{"job":q.claim(),"published_ids":[j["id"] for j in q.jobs() if j["state"]=="published"]})
            match = re.fullmatch(r"/(worker/)?jobs/(\d+)(?:/(retry|cancel|progress|finish|fail))?",path)
            if not match:
                return self.reply(404,{"error":"Not found"})
            j = q.get(int(match[2]))
            if not j:
                return self.reply(404,{"error":"Job not found"})
            action = match[3]
            if worker and method == "POST" and j["state"] == "working":
                data = self.body()
                if action == "progress":
                    q.set(j["id"],"working",str(data.get("stage","working"))[:50],data.get("detail",""))
                elif action == "finish":
                    q.finish(j,data)
                elif action == "fail":
                    q.set(j["id"],"failed","failed",data.get("detail",""))
                else:
                    return self.reply(404)
            elif not worker:
                if method == "PATCH" and not action and j["state"] == "queued":
                    return self.reply(200,q.add(self.body(),j["id"]))
                if method == "POST" and action == "retry" and j["state"] == "failed":
                    with q.db:
                        raw = json.loads(q.db.execute("SELECT data FROM jobs WHERE id=?", (j["id"],)).fetchone()["data"])
                        raw["retried"] = True
                        q.db.execute("UPDATE jobs SET data=?,state='queued',stage='queued',detail='',updated=? WHERE id=?",
                                     (json.dumps(raw),time.time(),j["id"]))
                elif method == "POST" and action == "cancel" and j["state"] == "queued":
                    q.set(j["id"],"cancelled","cancelled")
                else:
                    return self.reply(409,{"error":"Action unavailable for this job state"})
            else:
                return self.reply(409,{"error":"Job is not active"})
            return self.reply(200,{"ok":True})

        def dispatch(self):
            try:
                self.route()
            except (ValueError,KeyError,TypeError) as e:
                self.reply(400,{"error":str(e)[:500]})
            except (Exception,SystemExit) as e:
                print("Queue request failed:",e,flush=True)
                self.reply(503,{"error":"Queue or catalog temporarily unavailable; check VPS logs"})

        do_GET = do_POST = do_PATCH = dispatch

    HTTPServer(("127.0.0.1",int(os.environ.get("VIDEO_QUEUE_PORT","8790"))),Handler).serve_forever()

if __name__ == "__main__":
    serve()
