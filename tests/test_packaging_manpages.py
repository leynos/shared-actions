"""Check missing and ambiguous man-page discovery failures."""

from __future__ import annotations

import typing as typ

import pytest

from test_support.packaging_manpages import _resolve_man_page
from test_support.packaging_records import DEFAULT_CONFIG

if typ.TYPE_CHECKING:
    from pathlib import Path


_TARGET = "test-host-target"


def test_missing_man_page_names_the_expected_stable_path(tmp_path: Path) -> None:
    """Reject absent stable and legacy man pages with their discovery context.

    Parameters
    ----------
    tmp_path : Path
        Empty target root with neither stable nor legacy generated output.
    """
    expected = (
        tmp_path
        / "generated-man"
        / _TARGET
        / "release"
        / f"{DEFAULT_CONFIG.bin_name}.1"
    )

    with pytest.raises(FileNotFoundError, match="man page not found") as raised:
        _resolve_man_page(tmp_path, _TARGET, DEFAULT_CONFIG)

    assert str(expected) in str(raised.value), (
        "The missing-page error must identify the expected stable output"
    )
    assert f"target/{_TARGET}/release/build/*/out/" in str(raised.value), (
        "The missing-page error must describe the legacy fallback searched"
    )


def test_ambiguous_legacy_man_pages_name_every_candidate(tmp_path: Path) -> None:
    """Reject two legacy results and identify both candidate paths.

    Parameters
    ----------
    tmp_path : Path
        Target root receiving two distinct legacy Cargo build outputs.
    """
    candidates = [
        tmp_path
        / _TARGET
        / "release"
        / "build"
        / f"{DEFAULT_CONFIG.name}-{suffix}"
        / "out"
        / f"{DEFAULT_CONFIG.bin_name}.1"
        for suffix in ("first", "second")
    ]
    for candidate in candidates:
        candidate.parent.mkdir(parents=True)
        candidate.write_text("generated manual", encoding="utf-8")

    with pytest.raises(RuntimeError, match="expected exactly one legacy") as raised:
        _resolve_man_page(tmp_path, _TARGET, DEFAULT_CONFIG)

    diagnostic = str(raised.value)
    assert "found 2" in diagnostic, "The ambiguity error must report both results"
    assert str(candidates[0]) in diagnostic, "The first candidate must be named"
    assert str(candidates[1]) in diagnostic, "The second candidate must be named"
