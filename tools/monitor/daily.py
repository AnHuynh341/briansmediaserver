"""Build the daily text report from today's checks and publish only reports."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta

from settings import BASE, HERE, ROOT, TIME_FMT, TZ, load_env, site_host

PENDING = BASE / "pending"
REPORT = re.compile(r"\d{4}/W\d{2}/\d{4}-\d{2}-\d{2}\.txt")
SERVICES = {"frontend": "FRONTEND", "appwrite": "DATABASE",
            "r2-media": "AUDIO STORAGE", "video-media": "VIDEO STORAGE"}


def summary(rows):
    up = sum(r[2] == "UP" for r in rows)
    available = [r for r in rows if r[2] in ("UP", "UNSTABLE")]
    durations = [int(r[4][:-2]) for r in available if re.fullmatch(r"\d+ms", r[4])]
    worst = [int(value[6:-2]) for r in available for value in r[5:]
             if re.fullmatch(r"worst=\d+ms", value)]
    if not rows:
        return "UNKNOWN", ["  No checks recorded"]
    status = "DOWN" if not available else "HEALTHY" if up == len(rows) else "UNSTABLE"
    lines = [f"  Uptime             : {100 * len(available) / len(rows):.2f}%",
             f"  Successful checks  : {up} / {len(rows)}"]
    if durations:
        lines.append(f"  Average response   : {sum(durations) / len(durations):.0f} ms")
        lines.append(f"  Worst response     : {max(worst + durations)} ms")
    return status, lines


def render(now, rows, latest, analytics):
    statuses, sections, incidents = [], [], []
    for service, title in SERVICES.items():
        checks = [r for r in rows if r[1] == service]
        status, lines = summary(checks)
        statuses.append(status)
        sections.extend(["", title, *lines])
        if service in ("r2-media", "video-media"):
            info = latest.get("storageInfo" if service == "r2-media" else "videoInfo") or {}
            if info.get("gb") is not None:
                sections.extend([f"  Data stored        : {info['gb']:.2f} GB",
                                 f"  Object count       : {info['objects']}"])
    for row in rows:
        if row[1] in SERVICES and row[2] in ("DOWN", "UNSTABLE"):
            # Only publish known status fields, never raw error text, URLs or headers.
            detail = row[3] if re.fullmatch(r"[0-9/]+|challenge|unexpected-page", row[3]) else "error"
            incidents.append(f"  {row[0][11:19]} - {row[1]} {row[2]} ({detail})")
    overall = next(s for s in ("DOWN", "UNSTABLE", "UNKNOWN", "HEALTHY") if s in statuses)
    timing = analytics.get("page_load_ms", "Unknown")
    if timing.isdigit():
        timing += " ms"
    return "\n".join([
        "W41IT DAILY REPORT", f"Date: {now:%F}", f"Week: {now:%G-W%V}", "=" * 42,
        "", "OVERALL STATUS", f"  Status             : {overall}", *sections,
        "", "ANALYTICS", f"  Host               : {site_host()}",
        f"  Visits             : {analytics.get('visits', 'Unknown')}",
        f"  Average load time  : {timing}", "", "INCIDENTS", *(incidents or ["  None"]),
        "", "=" * 42, f"Generated: {now.strftime(TIME_FMT)}", "",
    ])


def generate():
    load_env()
    now = datetime.now(TZ)
    log = BASE / "logs/health.log"
    text = log.read_text(errors="replace").splitlines()
    rows = [line.split(" | ") for line in text if line.startswith(f"{now:%F} ")]
    rows = [r for r in rows if len(r) >= 5]
    if not rows:
        raise RuntimeError("No health checks recorded today")
    try:
        dashboard = json.loads((BASE / "data/dashboard.json").read_text())
        latest = dashboard["latest"] if str(dashboard["generated"]).startswith(f"{now:%F}") else {}
    except (OSError, ValueError, KeyError):
        latest = {}
    result = subprocess.run([sys.executable, str(HERE / "web-analytics.py")],
                            stdout=subprocess.PIPE, text=True)
    analytics = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    target = PENDING / now.strftime("%G/W%V/%F.txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.with_suffix(".tmp").write_text(render(now, rows, latest, analytics))
    target.with_suffix(".tmp").replace(target)
    print(f"Prepared {target}")
    # The shell holds the same lock as check-health.sh during rotation.
    cutoff = (now - timedelta(days=6)).strftime("%F")
    with log.with_suffix(".tmp").open("w") as fp:
        for line in text:
            if line[:10] >= cutoff and " | " in line:
                print(line, file=fp)
    log.with_suffix(".tmp").replace(log)


def git(*args, data=None, env=None):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, timeout=75, env=env,
                          stdout=subprocess.PIPE, text=True, input=data).stdout.strip()


def publish():
    files = {p.relative_to(PENDING).as_posix(): p for p in PENDING.glob("*/*/*.txt")
             if REPORT.fullmatch(p.relative_to(PENDING).as_posix())}
    if not files:
        return
    # Use a private index based on the latest remote, never the VPS working tree.
    with tempfile.TemporaryDirectory() as temp:
        env = dict(os.environ, GIT_INDEX_FILE=temp + "/index", GIT_TERMINAL_PROMPT="0")
        def stage(path, content):
            blob = git("hash-object", "-w", "--stdin", data=content, env=env)
            git("update-index", "--add", "--cacheinfo", "100644", blob,
                "monitor/reports/" + path, env=env)

        git("fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main", env=env)
        head = git("rev-parse", "refs/remotes/origin/main")
        git("read-tree", head, env=env)
        old = set(json.loads(git("show", head + ":monitor/reports/index.json")))
        for path, source in files.items():
            stage(path, source.read_text())
        stage("index.json", json.dumps(sorted(old.union(files), reverse=True), indent=2) + "\n")
        tree = git("write-tree", env=env)
        if tree != git("rev-parse", head + "^{tree}"):
            commit = git("commit-tree", tree, "-p", head, "-m",
                         "Monitor daily report " + max(files)[-14:-4], env=env)
            git("push", "origin", commit + ":refs/heads/main", env=env)
    for path in files.values():
        path.unlink()


if __name__ == "__main__":
    if sys.argv[1:] == ["--publish"]:
        for attempt in range(5):
            try:
                publish()
                break
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if attempt == 4:
                    raise
                time.sleep(15 * 2 ** attempt)
    else:
        generate()
