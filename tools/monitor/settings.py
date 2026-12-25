"""Shared locations and site identity for the VPS jobs."""
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = Path(os.getenv("MONITOR_STATE_DIR", Path.home() / ".local/state/w41it-monitor"))
CONFIG = Path(os.getenv("MONITOR_CONFIG", Path.home() / ".config/mediser-monitor/config.env"))
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
TIME_FMT = "%Y-%m-%d %H:%M:%S"


def load_env():
    # The legacy config contains plain or quoted KEY=value lines. Never execute it.
    for raw in CONFIG.read_text(encoding="utf-8").splitlines():
        line = raw.strip().removeprefix("export ").lstrip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (v.strip() for v in line.split("=", 1))
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key):
            continue
        value = re.sub(r"\s+#.*$", "", value).strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def required(name):
    if not os.getenv(name):
        raise RuntimeError(f"Missing config value: {name}")
    return os.environ[name]


def site_url():
    # A single source for curl, Chromium and both RUM queries. Intentionally
    # supersedes the two github.io values in old VPS config files.
    url = os.getenv("MONITOR_SITE_URL") or "https://" + (ROOT / "CNAME").read_text().strip()
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or any(c.isspace() for c in url)):
        raise ValueError("Expected an HTTPS monitor site URL with no credentials, query or fragment")
    return url.rstrip("/") + "/"


def site_host():
    return urlsplit(site_url()).hostname


def timestamp():
    return datetime.now(TZ).strftime(TIME_FMT)


def r2_client():
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3", endpoint_url=required("R2_ENDPOINT"), region_name="auto",
        aws_access_key_id=required("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=required("R2_SECRET_ACCESS_KEY"),
        config=Config(signature_version="s3v4", connect_timeout=8, read_timeout=15,
                      retries={"max_attempts": 2}),
    )


def storage_totals(client, bucket):
    count = size = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for obj in page.get("Contents", []):
            count += 1
            size += obj["Size"]
    return count, size
