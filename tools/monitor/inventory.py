"""Use one video inventory for latency samples, storage and throughput."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from settings import BASE

VIDEO_DEFAULT = "https://w41it-video-r2.meochon341.workers.dev"


def video_inventory():
    remote = os.getenv("VIDEO_R2_REMOTE", "r2:w41it-video").rstrip("/")
    cache = BASE / "data/video-inventory.json"
    ttl = int(os.getenv("VIDEO_PROBE_CACHE_SECONDS", "3600"))
    entries = None
    try:
        data = json.loads(cache.read_text())
        if data["remote"] == remote:
            entries = data["entries"]
            if time.time() - cache.stat().st_mtime < ttl:
                return entries
    except (OSError, KeyError, ValueError):
        pass
    try:
        result = subprocess.run(
            ["rclone", "lsjson", remote, "--recursive", "--files-only"],
            capture_output=True, text=True, check=True, timeout=60,
        )
        fresh = {}
        for item in json.loads(result.stdout):
            key = item.get("Path") or item.get("Name") or ""
            if Path(key).name.lower() in {"video.mp4", "video.mkv", "video.webm"}:
                fresh[key] = int(item["Size"])
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"remote": remote, "entries": fresh}))
        tmp.replace(cache)
        return fresh
    except (OSError, ValueError, subprocess.SubprocessError):
        if entries is None:
            raise
        print("Video inventory scan failed. Reusing cached inventory.", file=sys.stderr)
        return entries


def video_urls():
    base = os.getenv("VIDEO_R2_BASE_URL", VIDEO_DEFAULT).rstrip("/")
    return [f"{base}/{quote(key, safe='/')}" for key in sorted(video_inventory())]
