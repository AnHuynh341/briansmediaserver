# Download Manager (VPS + Fedora worker)

Only download and republish media you have permission to use. This is a single-workstation queue; no inbound connection to Fedora, no new bucket. The worker selects H.264/AAC at <=720p, prefers <=30 fps, falls back to lower resolution, verifies 8-bit yuv420p, and stream-copies to faststart MP4. It never video-encodes. If compatible streams are unavailable the job fails visibly. It uploads directly with the existing rclone R2 remote and the VPS writes the existing Appwrite catalog.

## VPS

Check out this branch/release on the VPS. Use the existing tools/video-add environment (APPWRITE_API_KEY, VIDEO_ADMIN_USER_ID, existing project/database settings). Create a private queue environment with mode 600, for example /etc/w41it-video-queue.env:

    VIDEO_ADD_ENV_FILE=/path/to/existing/video-add.env
    VIDEO_ADMIN_USER_ID=6a74abd00005cc027457
    VIDEO_QUEUE_ORIGIN=https://inv.anhuynh341.online
    VIDEO_QUEUE_TOKEN=REPLACE_WITH_RANDOM_TOKEN
    VIDEO_QUEUE_DB=/var/lib/w41it-video-queue/jobs.sqlite
    VIDEO_QUEUE_PORT=8790

Generate the token locally with openssl rand -hex 32. Use the same token only on the workstation; never commit it. Use the actual site origin (no path). Run under a dedicated unprivileged account that can read the existing Appwrite credential and write the queue DB. Example systemd service (adjust paths and account):

    [Unit]
    Description=W41IT download queue
    After=network-online.target
    Wants=network-online.target
    [Service]
    User=fedora
    EnvironmentFile=/etc/w41it-video-queue.env
    StateDirectory=w41it-video-queue
    ExecStart=/usr/bin/python3 /home/fedora/repos/briansmediaserver/tools/video-queue-server.py
    Restart=on-failure
    NoNewPrivileges=true
    [Install]
    WantedBy=multi-user.target

Ensure VIDEO_QUEUE_DB parent is writable by User; systemd StateDirectory handles this. Expose the loopback port through your existing HTTPS Nginx configuration, e.g. a dedicated queue hostname with valid TLS:

    location / {
        proxy_pass http://127.0.0.1:8790;
        proxy_set_header Host $host;
        proxy_read_timeout 120s;
        client_max_body_size 16k;
    }

Do not expose port 8790 directly. Browser requests verify the short-lived Appwrite JWT against /account and the verified admin ID; worker routes use a separate shared token. Restrict HTTPS origin to the actual frontend. No secrets belong in frontend code. Enable the VPS systemd service after configuring Nginx.

## Fedora

Install yt-dlp, ffmpeg/ffprobe and rclone. Configure existing R2 remote with write/read rights to the video prefix. Keep yt-dlp updated. Mount your HDD persistently, then make a dedicated directory owned by your user (replace example mount with the actual mount shown by findmnt). Never use your SSD mount:

    findmnt -o TARGET,SOURCE,FSTYPE
    mkdir -p /mnt/hdd/media-worker

Create ~/.config/w41it/video-worker.env (chmod 600):

    VIDEO_QUEUE_URL=https://YOUR-QUEUE-HOST
    VIDEO_QUEUE_TOKEN=THE_SAME_RANDOM_TOKEN
    VIDEO_WORKER_MOUNT=/mnt/hdd
    VIDEO_WORKER_DIR=/mnt/hdd/media-worker
    VIDEO_WORKER_MIN_FREE_GB=10
    VIDEO_R2_REMOTE=r2:w41it-video

Run as your normal user so rclone can find its existing config. Example ~/.config/systemd/user/w41it-video-worker.service (replace repository path as needed):

    [Unit]
    Description=W41IT video download worker
    [Service]
    EnvironmentFile=%h/.config/w41it/video-worker.env
    ExecStart=/usr/bin/python3 %h/repos/briansmediaserver/tools/video-queue-worker.py
    Restart=on-failure
    RestartSec=15
    Nice=15
    IOSchedulingClass=idle
    CPUQuota=200%
    MemoryMax=1G
    NoNewPrivileges=true
    [Install]
    WantedBy=default.target

    systemctl --user daemon-reload
    systemctl --user enable --now w41it-video-worker.service
    sudo loginctl enable-linger "$USER"

The HDD must be mounted before the worker starts; it refuses to use an unmounted path. Worker temp files and cache are on the HDD. Only one job runs; service restart resumes the active job using its existing files. No source media is deleted; successful worker-owned temp directories are removed. Failed job files remain for retry. The worker does not start downloads if the configured free-space floor is already crossed (not a hard disk quota).

## Use

Deploy the updated static site as usual. Sign in as verified administrator, open Admin Terminal > Download Manager. The configured HTTPS queue endpoint is fixed to queue.anhuynh341.online. Pick an existing channel or enter a new channel name; enter the YouTube URL and subtitle languages. Keep the original-title option or enter a custom title. IDs are generated automatically. Submit as many jobs as desired. Queued jobs can be edited or cancelled; failed jobs retried. The worker comes online automatically when Fedora is awake. A published item appears automatically on the next live catalog refresh (about ten seconds while the video view is visible). Existing upload scripts and Cloudflare analytics are unchanged.

## Limits and smoke test

Single worker only: do not reuse its token on multiple machines. The existing Appwrite catalog is a single shared JSON row, so avoid simultaneous manual catalog changes or manual video-add publication during worker publication. Uploads use immutable R2 destinations and verify size; if an old orphan conflicts, resolve it manually rather than overwrite. Failed jobs retain their reserved destination and files. Cancel is available only before processing. No automatic transcoding, hardware encoding, automatic captions, or queue reordering in this version. The status shows stage and command progress text, not a guaranteed numeric percentage.

Test with a short authorized video: queue while Fedora is off; boot and verify download, remux, upload, publication, playback, thumbnail/subtitles and HDD cleanup. Test duplicate ID, invalid URL, unauthorized browser, missing HDD, worker restart and failure/retry. Keep the feature branch unmerged until these checks pass in your environment.

Local unit tests (no Appwrite, R2 or YouTube credentials needed):

    python3 -m unittest discover -s tests -p 'test_video_queue.py'


## Download Manager polish

The frontend uses the fixed HTTPS endpoint https://queue.anhuynh341.online. Original titles are selected by default and resolved by the worker using yt-dlp metadata. Channel IDs are generated from a new channel name; video IDs encode the exact YouTube ID. Existing IDs and jobs remain unchanged. Both VPS and Fedora need the updated scripts before using the new form. Visible video views poll the catalog every ten seconds and refresh only when it changes; this does not reload the page or restart playback.
