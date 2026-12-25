#!/usr/bin/env bash
source "$(dirname "$0")/runtime.sh"
exec 8>"$STATE/report.lock"
flock -n 8 || exit 0
"$HERE/daily-report.sh"
exec python3 "$HERE/daily.py" --publish
