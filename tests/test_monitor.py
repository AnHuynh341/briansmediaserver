"""Offline integration checks for the W41IT monitor and cron migration."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools/monitor"
sys.path.insert(0, str(TOOLS))
import daily
import health
import inventory
import migrate
import settings


def script(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


analytics = script("web-analytics")
dashboard = script("publish-dashboard")
throughput = script("video-throughput")


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        changes = patch.dict(os.environ, {"HOME": temp.name, "PATH": os.environ["PATH"],
                  "GIT_AUTHOR_NAME": "Test", "GIT_COMMITTER_NAME": "Test",
                  "GIT_AUTHOR_EMAIL": "test@example.org", "GIT_COMMITTER_EMAIL": "test@example.org",
                  "FRONTEND_URL": "https://anhuynh341.github.io/briansmediaserver/",
                  "WEB_ANALYTICS_HOST": "anhuynh341.github.io",
                  "CLOUDFLARE_ACCOUNT_ID": "test", "R2_BUCKET": "test"}, clear=True)
        changes.start()
        self.addCleanup(changes.stop)

    def test_site_identity_and_analytics(self):
        host = (ROOT / "CNAME").read_text().strip()
        self.assertEqual(settings.site_url(), "https://" + host + "/")
        now = datetime(2026, 12, 26, 3, 30, tzinfo=settings.TZ)
        dims = {"datetimeHour": "2026-12-25T20:00:00Z"}
        response = {"data": {"viewer": {"accounts": [{
            "pageloadAll": [{"dimensions": dims, "sum": {"visits": 12}}],
            "pageloadWithoutBots": [{"dimensions": dims, "sum": {"visits": 7}}],
            "performance": [{"dimensions": dims, "avg": {"pageLoadTime": 1234000}}],
        }]}}}
        with patch.object(analytics, "graphql", return_value=response) as query:
            self.assertEqual(analytics.today(now), {"visits": 12, "visitsWithoutBots": 7, "pageLoad": 1234})
            chart = analytics.hourly(now)
            self.assertEqual(query.call_args_list[0].args[1]["start"], "2026-12-25T17:00:00Z")
            self.assertEqual([call.args[1]["host"] for call in query.call_args_list], [host, host])
            self.assertEqual(len(chart["visits"]["labels"]), 24)
            self.assertEqual(chart["visits"]["withoutBots"][-1], 7)
            self.assertEqual(chart["pageLoad"]["values"][-1], 1234)
        os.environ["MONITOR_SITE_URL"] = "https://media.example.net/site"
        self.assertEqual(settings.site_host(), "media.example.net")
        self.assertEqual(settings.site_url(), "https://media.example.net/site/")

    def test_frontend_and_range_checks(self):
        url = settings.site_url()
        html = (ROOT / "index.html").read_text()
        self.assertIn('href="./monitor/"', html)
        self.assertIn('data-cf-beacon=', html)
        response = {"body": html, "code": "200", "headers": "", "target": url}

        def curl(cmd, **kwargs):
            Path(cmd[cmd.index("-o") + 1]).write_text(response["body"])
            Path(cmd[cmd.index("--dump-header") + 1]).write_text(response["headers"])
            return SimpleNamespace(returncode=0, stdout=f"{response['code']} 0.123 {response['target']}")

        with patch.object(subprocess, "run", side_effect=curl):
            self.assertEqual(health.request(url, frontend=True), (True, "200", 123))
            response["target"] = "https://elsewhere.example/"
            self.assertFalse(health.request(url, frontend=True)[0])
            response.update(target=url, headers="cf-mitigated: challenge\n")
            self.assertEqual(health.request(url, frontend=True)[1], "challenge")
            response.update(headers="", body="<h1>Just a moment...</h1>")
            self.assertFalse(health.request(url, frontend=True)[0])
            self.assertFalse(health.request(url, media=True)[0])
            response.update(code="206", body="bytes")
            self.assertTrue(health.request(url, media=True)[0])

    def test_chromium_exit_zero_error_page(self):
        with patch.object(health, "BASE", self.base), patch.object(subprocess, "run") as run:
            (self.base / "logs").mkdir()
            os.environ["CHROMIUM"] = "/test/browser"
            run.return_value = SimpleNamespace(returncode=0, stdout="<html>Error</html>")
            self.assertEqual(health.browser_probe(), 1)
            self.assertEqual(run.call_args.args[0][-1], settings.site_url())
            run.return_value.stdout = (ROOT / "index.html").read_text()
            self.assertEqual(health.browser_probe(), 0)

    def test_cron_migration_is_idempotent(self):
        original = ("11 * * * * /opt/other-script\n"
                    "# 10 10 * * * ~/repos/site-mon/scripts/check-health.sh\n"
                    "*/5 * * * * ~/repos/site-mon/scripts/check-health.sh\n"
                    "57 23 * * 1-6 $HOME/repos/site-mon/scripts/push-report.sh "
                    ">> $HOME/repos/site-mon/logs/cron.log 2>&1\n")
        proposed = migrate.plan(original)
        self.assertEqual(proposed, migrate.plan(proposed))
        self.assertTrue(proposed.startswith(original.split("*/5")[0]))
        self.assertIn(f"57 23 * * 1-6 {TOOLS}/push-report.sh", proposed)
        self.assertEqual(proposed.count("hourly-page-load.sh"), 1)
        self.assertNotIn("site-mon/logs", proposed)
        with self.assertRaises(ValueError):
            migrate.plan(original + "*/5 * * * * ~/repos/site-mon/scripts/check-health.sh\n")

    def test_inventory_cached_and_encoded(self):
        items = [{"Path": "TV show/E01/video.mkv", "Size": 35},
                 {"Path": "猫/video.mp4", "Size": 78}, {"Path": "cover.jpg", "Size": 12}]
        with patch.object(inventory, "BASE", self.base), patch.object(subprocess, "run") as run:
            run.return_value = SimpleNamespace(stdout=json.dumps(items))
            self.assertEqual(len(inventory.video_inventory()), 2)
            self.assertIn("TV%20show", inventory.video_urls()[0])
            self.assertIn("%E7%8C%AB", inventory.video_urls()[1])
            self.assertEqual(run.call_count, 1)

    def test_health_survives_cloudflare_api_failure(self):
        log = self.base / "health.log"
        out = self.base / "dashboard.json"
        stamp = settings.timestamp()
        log.write_text(f"{stamp} | frontend | UP | 200 | 76ms\n"
                       f"{stamp} | appwrite | UP | 200 | 44ms\n"
                       f"{stamp} | r2-media | UP | 2/2 | 100ms | worst=101ms | samples=99,101\n"
                       f"{stamp} | video-media | DOWN | 0/1 | 0ms | worst=0ms | samples=FAIL\n")
        with (patch.multiple(dashboard, LOG=log, OUT=out), patch.object(dashboard, "load_env"),
              patch.object(dashboard, "r2_client") as client,
              patch.object(dashboard, "get_web_analytics", side_effect=RuntimeError("offline")),
              patch.object(dashboard, "storage_totals", return_value=(2, 1000000000)),
              patch.object(dashboard, "video_inventory", return_value={"test": 123})):
            dashboard.main()
            data = json.loads(out.read_text())
            self.assertIsNone(data["latest"]["analytics"]["visits"])
            self.assertEqual(data["latest"]["video"]["status"], "DOWN")
            self.assertEqual(data["latest"]["frontend"]["ms"], 76)
            self.assertEqual(data["audioProbeHealth"]["good"], 2)
            self.assertEqual(data["videoProbeHealth"]["unstable"], 1)
            self.assertEqual(client.return_value.put_object.call_args.kwargs["CacheControl"], "no-store")

    def test_daily_numeric_max_and_video_outage(self):
        now = datetime.now(settings.TZ)
        stamp = now.strftime(settings.TIME_FMT)
        rows = [[stamp, "r2-media", "UP", "5/5", "95ms", "worst=99ms"],
                [stamp, "r2-media", "UP", "5/5", "115ms", "worst=160ms"],
                [stamp, "video-media", "DOWN", "0/5", "0ms", "worst=0ms"]]
        report = daily.render(now, rows, {}, {})
        self.assertIn("Worst response     : 160 ms", report)
        self.assertIn("Status             : DOWN", report)
        self.assertNotIn("Unknown ms", report)

    def test_push_isolated_from_staged_files_and_new_remote_commits(self):
        repo = self.base / "checkout"
        bare = self.base / "origin.git"
        other = self.base / "other"
        pending = self.base / "pending"

        def git(where, *args):
            return subprocess.check_output(["git", *args], cwd=where, text=True).strip()

        git(self.base, "init", "-q", "--bare", "-b", "main", str(bare))
        git(self.base, "init", "-q", "-b", "main", str(repo))
        git(repo, "remote", "add", "origin", str(bare))
        (repo / "monitor/reports").mkdir(parents=True)
        (repo / "monitor/reports/index.json").write_text("[]\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "initial")
        git(repo, "push", "-q", "origin", "main")
        git(self.base, "clone", "-q", str(bare), str(other))
        (other / "keep.txt").write_text("another site change")
        git(other, "add", ".")
        git(other, "commit", "-qm", "Unrelated update")
        git(other, "push", "-q")
        (repo / "private.env").write_text("keep local")
        git(repo, "add", "private.env")
        path = "2026/W52/2026-12-26.txt"
        (pending / path).parent.mkdir(parents=True)
        (pending / path).write_text("test report")
        with patch.multiple(daily, ROOT=repo, PENDING=pending):
            daily.publish()
        self.assertEqual(git(bare, "show", "main:keep.txt"), "another site change")
        self.assertEqual(git(bare, "show", "main:monitor/reports/" + path), "test report")
        self.assertEqual(git(repo, "diff", "--cached", "--name-only"), "private.env")
        self.assertNotIn("private.env", git(bare, "ls-tree", "-r", "--name-only", "main"))
        self.assertFalse((pending / path).exists())


if __name__ == "__main__":
    unittest.main()
