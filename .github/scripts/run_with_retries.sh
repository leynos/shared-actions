#!/usr/bin/env bash

# Run a command up to three times, pausing 2 and then 4 seconds.
#
# Usage: run_with_retries.sh [--temporary-errors-only] COMMAND [ARGUMENT...]
#
# Use this for a download that may fail for a passing reason, in place of
# `curl --retry`, which has no safe combination of options:
#   - plain `--retry` gives up when a connection is reset part-way;
#   - a server's `Retry-After` header overrides `--retry-delay`, so a throttling
#     server can stall the job for as long as it likes; and
#   - `--retry-max-time` limits that wait, but curl then exits 0 although it
#     downloaded nothing (https://github.com/curl/curl/issues/23838).
#
# The command must be safe to repeat. Its output passes through unchanged, and
# its last exit status is returned when every attempt fails.

set -uo pipefail

# For a downloader which reports a temporary failure as EX_TEMPFAIL (75),
# never retry a permanent error such as a failed checksum.
temporary_only=false
if [[ "${1:-}" == --temporary-errors-only ]]; then
  temporary_only=true
  shift
fi

attempts=3
attempt=1
while true; do
  # A condition, so that an `errexit` inherited through SHELLOPTS cannot end the
  # script at the first failure.
  if "$@"; then
    if [ "$attempt" -gt 1 ]; then
      echo "metric tool-install.attempts=${attempt}" >&2
    fi
    exit 0
  else
    status=$?
  fi
  if [[ "$temporary_only" == true && "$status" != 75 ]]; then
    exit "$status"
  fi
  if [ "$attempt" -ge "$attempts" ]; then
    echo "$1 failed after ${attempts} attempts" >&2
    exit "$status"
  fi
  echo "$1 attempt ${attempt} of ${attempts} failed with status ${status}; retrying" >&2
  sleep "$((attempt * 2))"
  attempt=$((attempt + 1))
done
