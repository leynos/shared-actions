"""The facts a reader of the job summary relies on."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_summary import summary


def _selection(**changes: object) -> dict:
    """Return a passing selection that was built and run."""
    return {
        "name": "default",
        "verdict": "pass",
        "run": True,
        "failure": None,
        "substitutions": [],
    } | changes


def _render(library: dict | None = None, **report: object) -> str:
    """Render a report of one library, or of none when skipped."""
    base = {"name": "lib", "verdict": "pass", "selections": [_selection()]}
    libraries = [] if "skipped" in report else [base | (library or {})]
    return summary(
        {"source": "workspace", "verdict": "pass", "libraries": libraries} | report
    )


def _failed(**failure: object) -> dict:
    """Return a library whose only selection failed."""
    selection = _selection(
        verdict="fail",
        failure={"stage": "build", "message": "boom", "floor": "1.94"} | failure,
    )
    return {"verdict": "fail", "selections": [selection]}


def test_a_crate_that_needs_a_newer_compiler_is_named() -> None:
    """The crate, both Rust versions and how it was reached are shown."""
    crate = {
        "name": "toonew",
        "version": "2.3.4",
        "rust_version": "1.99",
        "path": ["lib", "middle", "toonew"],
    }

    text = _render(_failed(too_new=[crate]), verdict="fail")

    for fact in ("toonew 2.3.4", "1.99", "1.94", "middle", "fail"):
        assert fact in text, (fact, text)


def test_a_crate_the_compiler_rejects_is_named() -> None:
    """The crate, its declared Rust, the error and the path are shown."""
    crate = {
        "name": "broken",
        "version": "0.5.1",
        "rust_version": "1.80",
        "error": "E0658",
        "path": ["lib", "middle", "broken"],
    }

    text = _render(_failed(rejected=[crate]), verdict="fail")

    for fact in ("broken 0.5.1", "1.80", "E0658", "middle"):
        assert fact in text, (fact, text)


def test_a_failure_with_no_named_crate_shows_stage_and_message() -> None:
    """There is still something to act on."""
    text = _render(_failed(stage="resolve"), verdict="fail")

    assert "resolve" in text, text
    assert "boom" in text, text


def test_substituted_crates_and_exclusions_are_listed() -> None:
    """A reader sees what was swapped in and what was not checked."""
    substituted = _selection(substitutions=[{"name": "sibling", "version": "0.2.0"}])
    exclusion = {"feature": "loom-tests", "reason": "model checking"}

    text = _render({"selections": [substituted], "exclusions": [exclusion]})

    for fact in ("sibling 0.2.0", "loom-tests", "model checking"):
        assert fact in text, (fact, text)


@pytest.mark.parametrize("unchecked", [True, False])
def test_an_unchecked_no_default_build_is_declared(*, unchecked: bool) -> None:
    """Only a library that leaves it out says so.

    Parameters
    ----------
    unchecked:
        Whether the declaration turns the build off.
    """
    text = _render({"no_default_features": not unchecked})

    assert ("no-default-features" in text) is unchecked, text


def test_a_skipped_check_gives_its_reason() -> None:
    """The reason the check did nothing is shown."""
    text = _render(skipped="only notes changed")

    assert "only notes changed" in text, text


@pytest.mark.parametrize("failed", [False, True], ids=["built", "never-built"])
def test_a_build_is_claimed_only_when_there_was_one(*, failed: bool) -> None:
    """A selection that stopped early was not built.

    Parameters
    ----------
    failed:
        Whether the selection failed.
    """
    failure = {"stage": "resolve", "message": "no"} if failed else None
    selection = _selection(run=False, failure=failure)

    text = _render({"selections": [selection]})

    assert "run = false" in text, text
    assert ("built" in text) is not failed, text
