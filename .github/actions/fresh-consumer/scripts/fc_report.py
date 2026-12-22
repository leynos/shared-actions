"""Render a report for a person, and check one against the bytes to publish."""

from __future__ import annotations

import typing as typ

from fc_archives import load_candidates
from fc_declaration import is_library, parse_declaration
from fc_model import FreshConsumerError, exact_toolchain

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fc_archives import Candidate
    from fc_declaration import Declaration
    from fc_model import Json
    from fc_toolchain import Cargo


def _too_new_lines(failure: Json) -> list[str]:
    """Name the crates that declare a compiler newer than the floor."""
    return [
        f"{crate['name']} {crate['version']} requires Rust "
        f"{crate['rust_version']}, floor is {failure['floor']}; path: "
        + " -> ".join(crate["path"])
        for crate in failure.get("too_new", [])
    ]


def _rejected_lines(failure: Json) -> list[str]:
    """Name the crates the compiler rejected."""
    return [
        f"{crate['name']} {crate['version']} (declares "
        f"{crate['rust_version'] or 'no rust-version'}) does not compile: "
        f"{crate['error']}; path: " + " -> ".join(crate["path"])
        for crate in failure.get("rejected", [])
    ]


def _cause(failure: Json) -> list[str]:
    """Return the lines that name what broke one selection."""
    if named := _too_new_lines(failure) or _rejected_lines(failure):
        return named
    message = failure["message"].splitlines()
    return [f"{failure['stage']}: " + " ".join(message[-6:])]


def _selection_lines(selection: Json) -> list[str]:
    """Render one feature selection."""
    note = "" if selection["run"] else " (built, not run: run = false)"
    failure = selection["failure"]
    causes = _cause(failure) if failure else []
    return [
        f"  - {selection['name']}: {selection['verdict']}{note}",
        *(f"    - {line}" for line in causes),
        *(
            f"    - substituted: {crate['name']} {crate['version']}"
            for crate in selection["substitutions"]
        ),
    ]


def _library_lines(library: Json) -> list[str]:
    """Render one library."""
    floor = library.get("rust_version") or "no rust-version"
    head = f"- **{library['name']}** {library.get('version', '')}"
    lines = [f"{head} on {floor}: {library['verdict']}"]
    if message := library.get("message"):
        lines.append(f"  - {message}")
    for selection in library["selections"]:
        lines += _selection_lines(selection)
    if library.get("no_default_features") is False:
        lines.append("  - no-default-features = false: not checked")
    lines += [
        f"  - excluded {item['feature']}: {item['reason']}"
        for item in library.get("exclusions", [])
    ]
    return lines


def summary(report: Json) -> str:
    """Return the report as Markdown for the job summary."""
    lines = [f"## Fresh consumer ({report['source']}): {report['verdict']}", ""]
    if skipped := report.get("skipped"):
        lines.append(f"Skipped: {skipped}.")
    for library in report["libraries"]:
        lines += _library_lines(library)
    return "\n".join(lines) + "\n"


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


def _selection_mismatch(library: Json, package: Json) -> str | None:
    """Return why the recorded selections do not fit the archive's manifest."""
    declaration = parse_declaration(package)
    if declaration is None:
        return "declares no consumer check"
    if _found(library) != _expected(declaration):
        return "was checked with other feature selections"
    toolchain = exact_toolchain(package["rust_version"] or "0")
    if {s["toolchain"] for s in library["selections"]} != {toolchain}:
        return f"was not checked on Rust {toolchain}"
    return None


def _mismatch(library: Json, candidate: Candidate) -> str | None:
    """Return why the evidence for one library does not fit its archive."""
    if library["verdict"] != "pass":
        return f"did not pass ({library['verdict']})"
    if library.get("sha256") != candidate.sha256:
        return "was checked from an archive with another digest"
    return _selection_mismatch(library, candidate.package)


def _refusal(report: Json) -> str | None:
    """Return why a report cannot admit anything."""
    kind = (report.get("schema_version"), report.get("source"))
    if kind != (1, "candidate"):
        return "the report is not a candidate report of a known schema"
    if report.get("verdict") != "pass":
        return "the report did not pass"
    return None


def _libraries(directory: Path, cargo: Cargo, work: Path) -> dict[str, Candidate]:
    """Return the library archives about to be published."""
    archives = sorted(directory.glob("*.crate"))
    candidates = load_candidates(cargo, archives, work / "admitted")
    libraries = {name: c for name, c in candidates.items() if is_library(c.package)}
    if not libraries:
        message = "there is no library to admit"
        raise FreshConsumerError(message)
    return libraries


def _problems(report: Json, libraries: dict[str, Candidate]) -> list[str]:
    """Compare the report's libraries with the archives."""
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


def admit(report: Json, directory: Path, cargo: Cargo, work: Path) -> list[str]:
    """Return why *report* does not admit the archives in *directory*.

    An empty list admits them. The release job packages again just before
    upload and calls this, so a different archive is never published on
    earlier evidence.
    """
    if refusal := _refusal(report):
        return [refusal]
    return _problems(report, _libraries(directory, cargo, work))
