"""Check a candidate report against the archives about to be published."""

from __future__ import annotations

import typing as typ

from fc_archives import load_candidates
from fc_declaration import parse_declaration
from fc_model import FreshConsumerError, exact_toolchain

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from fc_archives import Candidate
    from fc_declaration import Declaration
    from fc_model import Json
    from fc_toolchain import Cargo


def _expected(declaration: Declaration) -> list[tuple]:
    """Return the passing selections that a declaration requires."""
    return [
        (s.name, list(s.features), s.default_features, "pass")
        for s in declaration.selections
    ]


def _found(library: Json) -> list[tuple]:
    """Return the selections a report records for one library."""
    return [
        (s["name"], s["features"], s["default_features"], s["verdict"])
        for s in library["selections"]
    ]


def _selection_mismatch(library: Json, candidate: Candidate) -> str | None:
    """Return why the recorded selections do not fit the archive's manifest."""
    package = candidate.package
    declaration = parse_declaration(package)
    if declaration is None:
        return "declares no consumer check"
    if _found(library) != _expected(declaration):
        return "was checked with other feature selections"
    toolchain = exact_toolchain(package.rust_version or "0")
    if {s["toolchain"] for s in library["selections"]} != {toolchain}:
        return f"was not checked on Rust {toolchain}"
    return None


def _mismatch(library: Json, candidate: Candidate) -> str | None:
    """Return why the evidence for one library does not fit its archive."""
    if library["verdict"] != "pass":
        return f"did not pass ({library['verdict']})"
    if library.get("sha256") != candidate.sha256:
        return "was checked from an archive with another digest"
    return _selection_mismatch(library, candidate)


def _refusal(report: Json) -> str | None:
    """Return why a report cannot admit anything."""
    kind = (report.get("schema_version"), report.get("source"))
    if kind != (1, "candidate"):
        return "the report is not a candidate report of a known schema"
    if report.get("verdict") != "pass":
        return "the report did not pass"
    return None


def _unlisted(report: Json, candidates: cabc.Mapping[str, Candidate]) -> list[str]:
    """Return the archives on which the directory and the report disagree."""
    recorded = {
        (a["name"], a["version"], a["sha256"]) for a in report.get("archives", [])
    }
    offered = {(c.name, c.version, c.sha256) for c in candidates.values()}
    return [
        f"{name} {version} is not the same archive in the directory and the report"
        for name, version in sorted({entry[:2] for entry in recorded ^ offered})
    ]


def _library_problems(
    report: Json, libraries: cabc.Mapping[str, Candidate]
) -> list[str]:
    """Return why the recorded evidence does not fit the libraries."""
    checked = {entry["name"]: entry for entry in report["libraries"]}
    unmatched = [
        f"{name} is in the archives or the report but not both"
        for name in sorted(set(libraries) ^ set(checked))
    ]
    reasons = (
        (name, _mismatch(checked[name], libraries[name]))
        for name in sorted(set(libraries) & set(checked))
    )
    return unmatched + [f"{name} {reason}" for name, reason in reasons if reason]


def admission_problems(
    report: Json, candidates: cabc.Mapping[str, Candidate]
) -> list[str]:
    """Compare a report with the archives about to be published.

    Parameters
    ----------
    report:
        The candidate report.
    candidates:
        Every archive by package name, libraries or not.

    Returns
    -------
    list[str]
        Why the report does not admit them; empty when it does.
    """
    if refusal := _refusal(report):
        return [refusal]
    libraries = {n: c for n, c in candidates.items() if c.package.is_library}
    problems = _library_problems(report, libraries)
    # A library's own mismatch already names it.
    named = {problem.split(" ", 1)[0] for problem in problems}
    return problems + [
        p for p in _unlisted(report, candidates) if p.split(" ", 1)[0] not in named
    ]


def admit(report: Json, directory: Path, cargo: Cargo, work: Path) -> list[str]:
    """Read the archives in a directory and admit them against a report.

    The release job packages again just before upload and calls this, so a
    different archive is never published on earlier evidence.

    Parameters
    ----------
    report:
        The candidate report.
    directory:
        Where the `.crate` files to be published are.
    cargo:
        The Cargo that reads their manifests.
    work:
        A scratch directory.

    Returns
    -------
    list[str]
        Why the report does not admit them; empty when it does.

    Raises
    ------
    FreshConsumerError
        If the archives cannot be read or hold no library.
    """
    archives = sorted(directory.glob("*.crate"))
    candidates = load_candidates(cargo, archives, work / "admitted")
    if not any(c.package.is_library for c in candidates.values()):
        message = "there is no library to admit"
        raise FreshConsumerError(message)
    return admission_problems(report, candidates)
