# Shared by the cron entry points. Local state never goes into the checkout.
set -euo pipefail
umask 077
export TZ=Asia/Ho_Chi_Minh
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
STATE="${MONITOR_STATE_DIR:-$HOME/.local/state/w41it-monitor}"
mkdir -p "$STATE/logs" "$STATE/data"
