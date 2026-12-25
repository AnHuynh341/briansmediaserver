#!/usr/bin/env bash
source "$(dirname "$0")/runtime.sh"
LOG_FILE="$STATE/logs/throughput.log"
exec 9>"$STATE/throughput.lock"

if ! flock -n 9; then
    exit 0
fi

run_probe() {
    local kind="$1"

    if ! python3 \
        "$HERE/${kind}-throughput.py"
    then
        printf '%s | %s-throughput | FAILED | probe script error\n' \
            "$(date '+%Y-%m-%d %H:%M:%S')" \
            "$kind"
    fi
}

{
    run_probe video &
    video_pid=$!

    run_probe audio &
    audio_pid=$!

    wait "$video_pid"
    wait "$audio_pid"
} >> "$LOG_FILE" 2>&1
