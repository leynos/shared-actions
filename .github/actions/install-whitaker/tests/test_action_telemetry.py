"""Exercise the shipped reporting step without credentials."""

from __future__ import annotations

import subprocess

import pytest
from _action_manifest import step_by_name

from composite_fragments import bash_executable, require_posix_host

require_posix_host()


@pytest.mark.parametrize(
    ("route", "installer", "failed", "expected"),
    [
        ("true", "success", "false", "download failure=none"),
        ("false", "failure", "true", "local failure=installer"),
        ("false", "success", "true", "local failure=bootstrap"),
        ("v1.2.3\n::error::secret", "skipped", "true", "unknown failure=preparation"),
    ],
)
def test_bounded_record(route: str, installer: str, failed: str, expected: str) -> None:
    """Reject label injection and distinguish installer and bootstrap failures."""
    script = step_by_name("Report installer outcome")["run"]
    assert isinstance(script, str)
    result = subprocess.run(  # noqa: S603,TID251 - exercise the shipped Bash fragment.
        [bash_executable(), "-ec", script],
        env={
            "CACHE_OUTCOME": "success",
            "CACHE_HIT": "true",
            "NEEDS_INSTALL": route,
            "VALIDATION": "success",
            "INSTALLER": installer,
            "BOOTSTRAP_FAILED": failed,
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert (
        result.stdout == f"DF12_ACTION_V1 install-whitaker cache=hit path={expected}\n"
    )
