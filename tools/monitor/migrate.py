#!/usr/bin/env python3
"""Move the existing user's cron jobs without editing config.env or the old checkout."""
import argparse
import datetime
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from settings import BASE, CONFIG, HERE, ROOT, TZ, load_env, required, site_url

OLD = Path.home() / "repos/site-mon"
JOBS = {
    "check-health.sh": "*/5 * * * *",
    "hourly-page-load.sh": "0 * * * *",
    "push-report.sh": "57 23 * * 1-6",
}


def plan(original):
    # Preserve the schedule, wrappers, redirections and unrelated cron lines.
    if not all(re.fullmatch(r"[/A-Za-z0-9_.-]+", str(p)) for p in (HERE, BASE)):
        raise ValueError("Use paths without spaces or shell metacharacters for cron")
    lines, seen = [], set()
    for line in original.splitlines():
        if line.lstrip().startswith("#"):
            lines.append(line)
            continue
        for job in JOBS:
            for prefix in (str(OLD), "~/repos/site-mon", "$HOME/repos/site-mon", "${HOME}/repos/site-mon"):
                old = f"{prefix}/scripts/{job}"
                if old in line:
                    line = line.replace(old, str(HERE / job))
                    line = line.replace(prefix + "/logs/", str(BASE / "logs") + "/")
            if str(HERE / job) in line:
                if job in seen:
                    raise ValueError(f"Duplicate cron job for {job}. Check crontab -l before migrating.")
                seen.add(job)
        if re.search(r"site-mon/(?:scripts/|.*\b(?:check-health|push-report|hourly-page-load|daily-report|run-throughput)\.)", line):
            raise ValueError("Unrecognized site-mon job. Existing cron left alone.")
        lines.append(line)
    for job, schedule in JOBS.items():
        if job not in seen:
            lines.append(f"{schedule} {HERE / job} >> {BASE / 'logs/cron.log'} 2>&1")
    return "\n".join(lines) + "\n"


def crontab():
    result = subprocess.run(["crontab", "-l"], text=True, capture_output=True)
    if result.returncode and "no crontab for" not in result.stderr.lower():
        raise RuntimeError("Unable to read user crontab")
    return result.stdout


def preflight():
    for cmd in ("curl", "rclone", "flock", "git", "python3"):
        if not shutil.which(cmd):
            raise RuntimeError(f"Missing dependency: {cmd}")
    # Read settings in this process only. Do not pass secrets to git or cron.
    env = os.environ.copy()
    try:
        load_env()
        for name in ("APPWRITE_PROJECT_ID", "APPWRITE_API_KEY", "APPWRITE_ENDPOINT",
                     "R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
                     "CLOUDFLARE_ANALYTICS_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "R2_TEST_URL_1"):
            required(name)
        if not (os.getenv("CHROMIUM") or shutil.which("chromium-browser") or shutil.which("chromium")):
            raise RuntimeError("Missing Chromium. Set CHROMIUM in config.env to the binary path.")
        print("Monitoring", site_url())
    finally:
        os.environ.clear()
        os.environ.update(env)
    subprocess.run(["python3", "-c", "import boto3"], check=True)
    for args in (["var", "GIT_AUTHOR_IDENT"], ["var", "GIT_COMMITTER_IDENT"],
                 ["fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main"],
                 ["cat-file", "-e", "origin/main:monitor/reports/index.json"],
                 ["push", "--dry-run", "origin", "refs/remotes/origin/main:refs/heads/main"]):
        subprocess.run(["git", *args], check=True, stdout=subprocess.DEVNULL, cwd=ROOT, timeout=90)


def redirect_old():
    """Only retire the legacy page after cron is off the old repository."""
    def git(*args, env=None, data=None):
        return subprocess.run(["git", *args], cwd=OLD, env=env, input=data, text=True,
                              stdout=subprocess.PIPE, check=True, timeout=90).stdout.strip()

    remote = git("remote", "get-url", "--push", "origin")
    if not re.search(r"(?:@|//)github\.com[:/]AnHuynh341/site-mon(?:\.git)?$", remote, re.I):
        raise RuntimeError("Legacy origin does not match AnHuynh341/site-mon. Skipping redirect.")
    target = html.escape("https://" + (ROOT / "CNAME").read_text().strip() + "/monitor/", quote=True)
    page = f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>W41IT Monitor has moved</title>
<link rel="canonical" href="{target}">
<meta http-equiv="refresh" content="0;url={target}">
</head><body><a href="{target}">Open W41IT Monitor</a></body></html>
"""
    git("fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main")
    head = git("rev-parse", "refs/remotes/origin/main")
    current = git("rev-parse", head + ":index.html")
    blob = git("hash-object", "-w", "--stdin", data=page)
    if current == blob:
        return
    if current != "95fd98a4159c47ec100f5e34dab8682a48a6e844":
        raise RuntimeError("Legacy index.html has changed. Skipping redirect to preserve the edits.")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=tmp + "/index")
        git("read-tree", head, env=env)
        git("update-index", "--add", "--cacheinfo", "100644", blob, "index.html", env=env)
        tree = git("write-tree", env=env)
        commit = git("commit-tree", tree, "-p", head, "-m", "Redirect to the integrated W41IT monitor")
        git("push", "origin", commit + ":refs/heads/main")
    print("Legacy page redirected to", target)


def install():
    original = crontab()
    proposed = plan(original)
    preflight()
    for folder in ("logs", "data"):
        (BASE / folder).mkdir(parents=True, exist_ok=True)
    for name in ("logs/health.log", "logs/page-load-probe.log",
                 "data/audio-throughput.json", "data/video-throughput.json"):
        if (OLD / name).is_file() and not (BASE / name).exists():
            shutil.copyfile(OLD / name, BASE / name)
    if proposed != original:
        backup = BASE / datetime.datetime.now(TZ).strftime("crontab-%Y%m%d-%H%M%S.bak")
        with backup.open("x") as fp:
            fp.write(original)
        print("Crontab backup", backup, flush=True)
    subprocess.run([HERE / "check-health.sh"], check=True)
    payload = json.loads((BASE / "data/dashboard.json").read_text())
    print("Analytics host", payload["analyticsHost"])
    latest = payload["latest"]
    for name in ("frontend", "database", "storage", "video"):
        print(name, latest[name]["status"])
    if latest["analytics"]["visits"] is None:
        raise RuntimeError("Cloudflare query failed. Check account and token. Cron unchanged.")
    if latest["frontend"]["status"] != "UP":
        raise RuntimeError("The media page did not pass the check. Cron unchanged.")
    if all(value is None for value in payload["pageLoad"]["values"]):
        print("No RUM timings in 24h. Verify the Web Analytics hostname and beacon in Cloudflare.")
    subprocess.run([HERE / "hourly-page-load.sh"], check=True)
    if proposed != original:
        if crontab() != original:
            raise RuntimeError("Crontab changed during validation. Re-run the migration.")
        subprocess.run(["crontab", "-"], input=proposed, text=True, check=True)
    print("Monitor active. Logs in", BASE / "logs")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--redirect-old", action="store_true",
                        help="After migration, push only a redirect to the old site-mon homepage")
    args = parser.parse_args()
    if args.apply:
        install()
        if args.redirect_old:
            redirect_old()
    else:
        print(f"Using {CONFIG}. Run with --apply to migrate these jobs:")
        print("\n".join(line for line in plan(crontab()).splitlines() if str(HERE) in line))
