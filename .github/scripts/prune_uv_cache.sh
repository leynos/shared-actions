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
uv_last_status=0
uv_busy=0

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
    uv_last_status=0
    uv_busy=0
    return 0
  }
  status=$?
  uv_last_status="$status"
  uv_busy=0
  if [[ "$output" == *"Text file busy"* ]]; then
    uv_busy=1
  fi
  printf '%s\n' "$output" >&2
  return "$status"
}

run_prune_with_retry() {
  local attempt=1 status=0
  while :; do
    if prune_once; then
      return 0
    else
      status=$?
    fi
    if [[ "$uv_busy" -ne 1 || "$attempt" -ge "$attempts" ]]; then
      return "$status"
    fi
    printf '%s\n' \
      "uv is not executable yet (attempt ${attempt}/${attempts}); retrying in ${retry_delay}s" >&2
    sleep "$retry_delay"
    attempt=$((attempt + 1))
  done
}

if run_prune_with_retry; then
  if ! emit_metric success; then
    printf '%s\n' 'Could not write the uv cache prune success metric.' >&2
  fi
else
  if ! emit_metric failure; then
    printf '%s\n' 'Could not write the uv cache prune failure metric.' >&2
  fi
  exit "$uv_last_status"
fi
