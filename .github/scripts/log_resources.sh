#!/usr/bin/env bash
# Run a command, printing memory and disk headroom before it, at intervals
# while it runs, and after it. A runner that is lost uploads nothing, so the
# figures have to reach the live log.
#
# Usage: log_resources.sh <command> [argument...]
set -euo pipefail

report() {
  local memory disk
  memory=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || true)
  disk=$(df -Pm . 2>/dev/null | awk 'NR == 2 {print $4}' || true)
  echo "resources: $(date -u +%H:%M:%SZ) memory_available=${memory:-?}MiB disk_free=${disk:-?}MiB"
}

sample() {
  local sleeper=""
  # Take the sleep down too, or it keeps the step's output open.
  trap '[[ -z "$sleeper" ]] || kill "$sleeper" 2>/dev/null; exit 0' TERM
  while true; do
    sleep "${RESOURCE_INTERVAL_SECONDS:-300}" &
    sleeper=$!
    wait "$sleeper"
    report
  done
}

report
sample &
sampler=$!
trap 'kill "$sampler" 2>/dev/null || true; report' EXIT
"$@"
