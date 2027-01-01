"""Tests for the resource logger wrapped around the mutation run."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from plumbum import local

if sys.platform != "linux":
    pytestmark = pytest.mark.skip(reason="the logger reads /proc/meminfo")

SCRIPT = Path(__file__).resolve().parents[2] / ".github/scripts/log_resources.sh"


def test_samples_while_the_command_runs_and_keeps_its_exit_code() -> None:
    """Figures are printed during the run, and the command's failure survives."""
    with local.env(RESOURCE_INTERVAL_SECONDS="0.2"):
        command = local["bash"][str(SCRIPT), "bash", "-c", "sleep 1; exit 7"]
        status, out, _ = command.run(retcode=None, timeout=30)

    assert status == 7
    assert out.count("resources: ") >= 3, out
    assert re.search(r"memory_available=\d+MiB", out), out
    assert re.search(r"disk_free=\d+MiB", out), out


def test_returns_without_waiting_out_the_interval() -> None:
    """The sampler's sleep is stopped with the command, so the step can end."""
    with local.env(RESOURCE_INTERVAL_SECONDS="600"):
        status, out, _ = local["bash"][str(SCRIPT), "true"].run(
            retcode=None, timeout=30
        )

    assert status == 0
    assert out.count("resources: ") == 2, out
