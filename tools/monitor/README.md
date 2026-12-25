# W41IT monitor

[Open Site Monitor](https://inv.anhuynh341.online/monitor/) or use **Site Monitor** in the media library. The dashboard is a public static page. It reads the three existing R2 JSON feeds under `site-monitor/live/`. The media player keeps running in its original tab. No monitoring secrets or raw health logs belong in Git.

## Move the existing Fedora VPS jobs

Use the same user that runs the old jobs, with its existing GitHub access to both repositories, Python 3.10+, boto3, curl, Chromium, rclone, flock and crontab. A shallow checkout keeps the old project and any existing media development checkout untouched.

```bash
git clone --depth 1 git@github.com:AnHuynh341/briansmediaserver.git ~/repos/brians-monitor
cd ~/repos/brians-monitor
python3 tools/monitor/migrate.py
python3 tools/monitor/migrate.py --apply --redirect-old
```

The first invocation previews the schedule. The second validates dependencies and Git, imports the old local health log and throughput histories, runs a real check and dashboard upload, tests Cloudflare analytics and Chromium, then installs the crontab. It saves a private crontab backup under `~/.local/state/w41it-monitor/`. Existing schedules and unrelated jobs stay in place. Missing jobs default to five-minute checks, hourly browser loads and daily reports at 23:57 Monday through Saturday. Use Vietnam local time for the VPS cron schedule.

The optional `--redirect-old` step runs after the switch. It publishes a redirect in the old repository, leaving the archive and VPS files in place. It refuses to overwrite an edited homepage. If that step fails, the new cron is already active. Rerunning the migration is safe. To roll back cron, use `crontab /path/to/the/printed/backup`. If the redirect was published, revert that single commit in site-mon and fast-forward the old checkout before resuming its report pushes.

## Configuration

Keep `~/.config/mediser-monitor/config.env` private. The existing plain or quoted KEY=value entries work. The site URL and both Web Analytics queries follow the checkout's `CNAME`, ignoring legacy FRONTEND_URL and WEB_ANALYTICS_HOST values. Set MONITOR_SITE_URL to an HTTPS URL only if you need an override. After a future hostname change, update CNAME, Cloudflare Web Analytics and the R2 allowed origins, then update the VPS checkout with `git pull --ff-only`.

* Appwrite uses APPWRITE_ENDPOINT, APPWRITE_PROJECT_ID and APPWRITE_API_KEY.
* Audio and dashboard publishing use R2_ENDPOINT, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_TEST_URL_1 through R2_TEST_URL_5. The public dashboard needs GET access to dashboard.json, audio-throughput.json and video-throughput.json from the media site's HTTPS origin. Keep the existing keys and public base in sync with monitor/app.js.
* Video inventory uses the existing rclone remote (VIDEO_R2_REMOTE, default r2:w41it-video) and VIDEO_R2_BASE_URL. Fixed VIDEO_R2_TEST_URL_1 through VIDEO_R2_TEST_URL_5 are optional. The inventory cache lasts an hour. Probes require HTTP 206 and cap downloads. Throughput runs at :00 and :30.
* Web Analytics uses CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_ANALYTICS_TOKEN. The main page retains the existing beacon. Verify that Cloudflare collects data for the custom hostname if requests succeed but no RUM samples arrive. Browser-probe durations include Chromium startup and are kept separate from visitor timings. Set CHROMIUM if neither chromium-browser nor chromium is on the cron PATH.

## Checks and recovery

```bash
cd ~/repos/brians-monitor
python3 tools/monitor/web-analytics.py
tools/monitor/hourly-page-load.sh
tools/monitor/check-health.sh
tail -n 10 ~/.local/state/w41it-monitor/logs/health.log
python3 tests/test_monitor.py
```

Local state lives under `~/.local/state/w41it-monitor/`. A check marked challenge or unexpected-page means the public response failed validation. Confirm that Cloudflare serves the application to the VPS. API failures leave the other health readings available. Check the analytics host and token if the dashboard shows no visits or timing samples.

The daily job prepares reports in the private pending directory. It fetches the latest origin/main and uses an isolated Git index to publish only the dated text files and report list under monitor/reports. Newer site commits and the local checkout are preserved. Failed pushes leave reports queued. Retry with `python3 tools/monitor/daily.py --publish`. Raw health logs rotate after seven calendar days. The history imported from site-mon runs through December 25, 2026.
