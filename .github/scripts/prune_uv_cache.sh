#!/usr/bin/env bash

# Prune interpreter-bound script environments from the uv cache restored by
# the caller's setup-uv step while retaining reusable package downloads. The
# affected workflows and composite actions call this after cache setup and
# before their first uv command. Emit a bounded outcome metric and preserve
# uv's failure status so a stale environment cannot be used after a failed
# prune.
#
# `PRUNE_UV_ATTEMPTS` bounds the retries, and `PRUNE_UV_RETRY_DELAY` the pause
# between them. The retry exists for one race: setup-uv restores `uv` from the
# tool cache and the job starts the prune while that copy is still settling,
# so the kernel refuses to exec it (`Text file busy`). A real uv failure is
# returned straight away.

set -euo pipefail

attempts="${PRUNE_UV_ATTEMPTS:-3}"
retry_delay="${PRUNE_UV_RETRY_DELAY:-2}"

emit_metric() {
  local outcome="$1"
  local metric="uv-cache-prune.outcome=${outcome}"

  printf 'metric %s\n' "$metric"
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    printf 'metric %s\n' "$metric" >> "$GITHUB_STEP_SUMMARY"
  fi
}

prune_once() {
  local output status
  output="$(uv cache prune 2>&1)" && {
    printf '%s\n' "$output"
    return 0
  }
  status=$?
  printf '%s\n' "$output" >&2
  if [[ "$output" == *"Text file busy"* ]]; then
    return 75
  fi
  return "$status"
}

uv_status=0
attempt=1
while :; do
  if prune_once; then
    uv_status=0
    break
  else
    uv_status=$?
  fi
  if [[ "$uv_status" -ne 75 || "$attempt" -ge "$attempts" ]]; then
    break
  fi
  printf '%s\n' \
    "uv is not executable yet (attempt ${attempt}/${attempts}); retrying in ${retry_delay}s" >&2
  sleep "$retry_delay"
  attempt=$((attempt + 1))
done

if [[ "$uv_status" -eq 0 ]]; then
  if ! emit_metric success; then
    printf '%s\n' 'Could not write the uv cache prune success metric.' >&2
  fi
else
  if ! emit_metric failure; then
    printf '%s\n' 'Could not write the uv cache prune failure metric.' >&2
  fi
  exit "$uv_status"
fi
