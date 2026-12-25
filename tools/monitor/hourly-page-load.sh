#!/usr/bin/env bash
source "$(dirname "$0")/runtime.sh"
exec python3 "$HERE/health.py" --browser
