"""Check lane fingerprints against merge tree changes and receipt provenance."""

from __future__ import annotations

import hashlib
import runpy
import sys
import typing as typ
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SCRIPT = Path(__file__).resolve().parents[1] / "lane_receipt.py"
fingerprint: cabc.Callable[[bytes, str, str, str], str | None] = runpy.run_path(
    str(SCRIPT)
)["fingerprint"]
RULES = '{"build":["src/*"], "docs":["docs/*"], "*":["Cargo.lock"]}'


def _entry(path: bytes, content: bytes) -> bytes:
    """Render one NUL-terminated entry with a stable object ID."""
    oid = hashlib.sha256(content).hexdigest().encode()
    return b"100644 blob " + oid + b"\t" + path + b"\0"


@given(st.binary(), st.binary())
def test_only_unrelated_edits_preserve_key(before: bytes, after: bytes) -> None:
    """Include base changes and lockfiles but permit unrelated documentation."""
    src = _entry(b"src/nested/a\nfile", before)
    docs = _entry(b"docs/a", before)
    key = fingerprint(src + docs, RULES, "build", "v1")
    assert key
    assert key == fingerprint(src + _entry(b"docs/a", after), RULES, "build", "v1")
    assert key != fingerprint(
        src + docs + _entry(b"Cargo.lock", after), RULES, "build", "v1"
    )
    assert key != fingerprint(src + docs, RULES, "build", "v2")
    if before != after:
        assert key != fingerprint(
            _entry(b"src/nested/a\nfile", after) + docs, RULES, "build", "v1"
        )


@given(st.binary(), st.binary())
def test_unclaimed_files_force_execution(first: bytes, second: bytes) -> None:
    """Additional edits cannot restore eligibility after an unclaimed path."""
    tree = _entry(b"unexpected", first) + _entry(b"src/code", second)
    assert fingerprint(tree, RULES, "build", "v1") is None


@pytest.mark.parametrize(
    ("exact", "record", "expected"),
    [
        ("true", "green 41 1", "reuse"),
        ("false", "green 41 1", "run"),
        ("true", "green 41 2", "run"),
        ("true", "red 41 1", "run"),
        ("true", "reused 41 1", "run"),
    ],
)
def test_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exact: str,
    record: str,
    expected: str,
) -> None:
    """Replay the distributed adapter from outside the action directory."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "report"])
    key = "a" * 64
    for name, value in {
        "EXACT": exact,
        "KEY": key,
        "RECEIPT": "receipt",
        "GITHUB_OUTPUT": "output",
        "GITHUB_STEP_SUMMARY": "summary",
    }.items():
        monkeypatch.setenv(name, value)
    Path("receipt").write_text(f"{key} {record}", encoding="utf-8")
    runpy.run_path(str(SCRIPT), run_name="__main__")
    assert Path("output").read_text(encoding="utf-8") == f"decision={expected}\n"
