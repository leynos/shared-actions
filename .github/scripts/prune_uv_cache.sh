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

# Run `uv cache prune` once.
#
# The first argument receives uv's exit status and the second receives 1 when
# that failure was the ETXTBSY race, 0 otherwise. The caller owns both
# variables, so the function keeps no state of its own. `printf -v` is used
# rather than a nameref because macOS runners still ship bash 3.2. The
# function returns uv's status, which is 0 on success.
prune_once() {
  local status_var="$1"
  local busy_var="$2"
  # These names must not match the caller's variables: `printf -v` resolves
  # the name against the dynamically scoped caller, and a local here would
  # shadow it.
  local output rc=0 busy_flag=0

  if output="$(uv cache prune 2>&1)"; then
    printf '%s\n' "$output"
  else
    rc=$?
    if [[ "$output" == *"Text file busy"* ]]; then
      busy_flag=1
    fi
    printf '%s\n' "$output" >&2
  fi
  printf -v "$status_var" '%s' "$rc"
  printf -v "$busy_var" '%s' "$busy_flag"
  return "$rc"
}

run_prune_with_retry() {
  local attempt=1 status=0 busy=0
  while :; do
    if prune_once status busy; then
      return 0
    fi
    if [[ "$busy" -ne 1 || "$attempt" -ge "$attempts" ]]; then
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
  prune_status=$?
  if ! emit_metric failure; then
    printf '%s\n' 'Could not write the uv cache prune failure metric.' >&2
  fi
  exit "$prune_status"
fi
