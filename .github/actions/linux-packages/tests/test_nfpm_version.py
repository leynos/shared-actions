"""Check release selection stays at the packaging composition boundary."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import _packaging_utils as pkg_utils
import pytest

from test_support.nfpm_installation import _selected_nfpm_version


@pytest.mark.parametrize(
    ("environment", "expected"),
    [({}, "v2.44.1"), ({"NFPM_VERSION": "v9.8.7"}, "v9.8.7")],
    ids=["pinned-default", "explicit-environment-override"],
)
def test_nfpm_version_selection_uses_supplied_environment(
    environment: dict[str, str], expected: str
) -> None:
    """The version selector reads its supplied mapping and preserves the default.

    Parameters
    ----------
    environment : dict[str, str]
        Explicit environment snapshot used by the packaging boundary.
    expected : str
        Release selected from the snapshot or pinned default.
    """
    assert _selected_nfpm_version("v2.44.1", environment) == expected, (
        "The explicit environment must select the override or pinned release"
    )


def test_existing_nfpm_executable_bypasses_release_provisioning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An existing executable is yielded without resolving a release or tools."""
    expected = Path("/usr/bin/nfpm")
    monkeypatch.setattr(
        pkg_utils, "shutil", SimpleNamespace(which=lambda _name: str(expected))
    )
    monkeypatch.setattr(
        pkg_utils,
        "_selected_nfpm_version",
        lambda *_args: pytest.fail("Existing executable must bypass selection"),
    )
    monkeypatch.setattr(
        pkg_utils,
        "run_cmd",
        lambda *_args, **_kwargs: pytest.fail("Existing executable needs no tools"),
    )

    with pkg_utils.ensure_nfpm(tmp_path) as executable:
        assert executable == expected, (
            "The existing executable must bypass provisioning"
        )
