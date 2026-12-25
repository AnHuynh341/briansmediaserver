#!/usr/bin/env bash
source "$(dirname "$0")/runtime.sh"
exec 9>"$STATE/health.lock"
flock -w 240 9
exec python3 "$HERE/daily.py"
