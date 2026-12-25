"""Five-minute health checks and the independent hourly Chromium check."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from inventory import video_urls
from settings import BASE, load_env, required, site_url, timestamp


def is_media_page(html):
    # Cloudflare challenges, login redirects and soft 404s can all return HTML.
    return all(re.search(r"""\bid\s*=\s*["']?""" + marker + r"""(?:["'\s>])""", html)
               for marker in ("loginPage", "mainPage", "navVideo"))


def request(url, *, headers=(), media=False, frontend=False):
    """Keep response bodies and credential-bearing headers out of the logs."""
    with tempfile.TemporaryDirectory() as tmp:
        body = Path(tmp) / "body"
        response_headers = Path(tmp) / "headers"
        cmd = ["curl", "-q", "-sS", "--proto", "=https", "--max-time", "20",
               "--connect-timeout", "8", "--dump-header", str(response_headers),
               "-o", str(body), "-w", "%{http_code} %{time_total} %{url_effective}"]
        if headers:
            # Don't follow redirects with Appwrite credentials.
            cmd.extend(["--header", "@-"])
        else:
            cmd.extend(["--location", "--max-redirs", "4"])
        if media:
            cmd.extend(["--range", "0-" + os.getenv("LATENCY_RANGE_END", "32767"),
                        "--max-filesize", os.getenv("LATENCY_MAX_FILESIZE", "65536")])
        else:
            cmd.extend(["--compressed", "--max-filesize", "1048576"])
        try:
            result = subprocess.run(cmd + ["--", url], capture_output=True, text=True,
                                    input="\n".join(headers) + "\n", timeout=24)
            code, seconds, final = result.stdout.strip().split(" ", 2)
            ms = round(float(seconds) * 1000)
            if re.search(r"(?im)^cf-mitigated:\s*challenge", response_headers.read_text(errors="replace")):
                return False, "challenge", ms
            ok = result.returncode == 0
            if frontend:
                ok = (ok and code == "200" and urlsplit(final).netloc == urlsplit(url).netloc
                      and is_media_page(body.read_text(errors="replace")))
                if not ok and code == "200":
                    code = "unexpected-page"
            elif media:
                ok = ok and code == "206" and body.stat().st_size > 0
            else:
                ok = ok and code.startswith("2")
            return ok, code, ms
        except (OSError, subprocess.SubprocessError, ValueError):
            return False, "000", 0


def service_line(name, result):
    ok, code, ms = result
    return f"{timestamp()} | {name} | {'UP' if ok else 'DOWN'} | {code} | {ms}ms"


def samples(video):
    prefix = "VIDEO_R2_TEST_URL" if video else "R2_TEST_URL"
    fixed = [os.getenv(f"{prefix}_{i}") for i in range(1, 6)]
    if any(fixed) or not video:
        return [url for url in fixed if url]
    try:
        urls = video_urls()
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Could not list the video bucket", file=sys.stderr)
        return []
    if len(urls) <= 5:
        return urls
    return [urls[round(i * (len(urls) - 1) / 4)] for i in range(5)]


def media_line(video):
    urls = samples(video)
    name = "video-media" if video else "r2-media"
    limit = int(os.getenv("VIDEO_SLOW_MS", "2500") if video else os.getenv("R2_SLOW_MS", "1500"))
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda url: request(url, media=True), urls))
    values = [ms for ok, _, ms in results if ok]
    worst = max(values, default=0)
    average = sum(values) // len(values) if values else 0
    slow = (average if video else worst) >= limit
    status = "DOWN" if not values else "UNSTABLE" if slow or len(values) < len(urls) else "UP"
    csv = ",".join(str(ms) if ok else "FAIL" for ok, _, ms in results)
    return (f"{timestamp()} | {name} | {status} | {len(values)}/{len(urls)} | "
            f"{average}ms | worst={worst}ms | samples={csv}")


def check_health():
    frontend = service_line("frontend", request(site_url(), frontend=True))
    appwrite = service_line("appwrite", request(required("APPWRITE_ENDPOINT").rstrip("/") + "/health",
                           headers=["X-Appwrite-Project: " + required("APPWRITE_PROJECT_ID"),
                                    "X-Appwrite-Key: " + required("APPWRITE_API_KEY")]))
    lines = [frontend, appwrite, media_line(False), media_line(True)]
    with (BASE / "logs/health.log").open("a") as log:
        print(*lines, "-" * 100, sep="\n", file=log)


def browser_probe():
    browser = os.getenv("CHROMIUM") or shutil.which("chromium-browser") or shutil.which("chromium")
    outcome = "FAILED | chromium not found"
    if browser:
        with tempfile.TemporaryDirectory() as profile:
            start = time.monotonic()
            try:
                run = subprocess.run(
                    [browser, "--headless=new", "--disable-gpu", "--disable-dev-shm-usage",
                     "--no-first-run", "--no-default-browser-check", "--user-data-dir=" + profile,
                     "--virtual-time-budget=10000", "--dump-dom", site_url()],
                    capture_output=True, text=True, timeout=45,
                    env={k: os.environ[k] for k in ("HOME", "PATH", "LANG", "XDG_RUNTIME_DIR") if k in os.environ},
                )
                if run.returncode == 0 and is_media_page(run.stdout):
                    outcome = f"OK | {round((time.monotonic() - start) * 1000)}ms"
                else:
                    outcome = f"FAILED | unexpected page or exit={run.returncode}"
            except (OSError, subprocess.SubprocessError):
                outcome = "FAILED | browser launch or timeout"
    with (BASE / "logs/page-load-probe.log").open("a") as log:
        print(f"{timestamp()} | browser-probe | {outcome}", file=log)
    print(outcome)
    return 0 if outcome.startswith("OK") else 1


if __name__ == "__main__":
    load_env()
    (BASE / "logs").mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ["--browser"]:
        sys.exit(browser_probe())
    check_health()
