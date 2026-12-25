#!/usr/bin/env bash
source "$(dirname "$0")/runtime.sh"
exec 9>"$STATE/health.lock"
flock -n 9 || exit 0
minute=$(date +%M)
python3 "$HERE/health.py"
if [[ "$minute" == 00 || "$minute" == 30 ]]; then
    nohup "$HERE/run-throughput.sh" 9>&- </dev/null >/dev/null 2>&1 &
fi
python3 "$HERE/publish-dashboard.py"
