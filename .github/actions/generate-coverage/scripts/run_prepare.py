#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["plumbum"]
# ///
"""Run the caller's ``prepare-command`` before the timed coverage step.

A repository whose tests start nested builds (``trybuild`` fixture trees, a
child ``cargo build``) can pay for them here, once, before the measured run
starts. The run that follows is bounded by the ``cargo-wait-timeout`` watchdog,
which exists to catch a hang. A cold build that waits for a shared compile slot
is not a hang, so it must not be charged to that budget.

The command therefore gets no wall-clock cap of its own: the job's
``timeout-minutes`` bounds it. It runs under ``bash -euo pipefail`` from the
step's working directory, in the job's environment, and an empty command is a
no-op. A non-zero exit is this script's exit, so the step fails with the
command's own status.
"""

from __future__ import annotations

import os
import sys

from plumbum import local

#: The environment variable the action's step passes the input in.
COMMAND_VARIABLE = "INPUT_PREPARE_COMMAND"


def run_prepare(command: str) -> int:
    """Run *command* under bash and return its exit status.

    An empty or whitespace-only command runs nothing and returns 0, so the
    default input costs nothing. The child inherits this process's streams, so
    its output is the step's output.
    """
    if not command.strip():
        return 0
    sys.stdout.write("Running the caller-supplied prepare command\n")
    sys.stdout.flush()
    # Inherit the job's streams, so the command's output is the step's output.
    proc = local["bash"]["-euo", "pipefail", "-c", command].popen(
        stdin=None, stdout=None, stderr=None
    )
    status = proc.wait()
    if status != 0:
        sys.stderr.write(f"::error::prepare-command exited with status {status}\n")
    return status


def main() -> int:
    """Read the input from the environment and run it."""
    return run_prepare(os.environ.get(COMMAND_VARIABLE, ""))


if __name__ == "__main__":
    raise SystemExit(main())
