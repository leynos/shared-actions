"""Render a report for a person, and check one against the bytes to publish."""

from __future__ import annotations

import typing as typ

from fc_archives import digest, load_candidates
from fc_declaration import is_library, parse_declaration
from fc_model import FreshConsumerError, exact_toolchain

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fc_model import Json
    from fc_toolchain import Cargo


def _cause(failure: Json) -> list[str]:
    """Return the lines that name what broke one selection."""
    lines = [
        f"{crate['name']} {crate['version']} requires Rust "
        f"{crate['rust_version']}, floor is {failure['floor']}; path: "
        + " -> ".join(crate["path"])
        for crate in failure.get("too_new", [])
    ]
    if not lines:
        for crate in failure.get("rejected", []):
            declared = crate["rust_version"] or "no rust-version"
            lines.append(
                f"{crate['name']} {crate['version']} (declares {declared}) does "
                f"not compile: {crate['error']}; path: " + " -> ".join(crate["path"])
            )
    if not lines:
        message = failure["message"].splitlines()
        lines.append(f"{failure['stage']}: " + " ".join(message[-6:]))
    return lines


def summary(report: Json) -> str:
    """Return the report as Markdown for the job summary."""
    lines = [f"## Fresh consumer ({report['source']}): {report['verdict']}", ""]
    if report.get("skipped"):
        lines.append(f"Skipped: {report['skipped']}.")
    for library in report["libraries"]:
        head = f"- **{library['name']}** {library.get('version', '')}"
        floor = library.get("rust_version")
        lines.append(f"{head} on {floor or 'no rust-version'}: {library['verdict']}")
        if library.get("message"):
            lines.append(f"  - {library['message']}")
        for selection in library["selections"]:
            note = "" if selection["run"] else " (built, not run: run = false)"
            lines.append(f"  - {selection['name']}: {selection['verdict']}{note}")
            if selection["failure"]:
                lines += [f"    - {line}" for line in _cause(selection["failure"])]
            for crate in selection["substitutions"]:
                lines.append(f"    - substituted: {crate['name']} {crate['version']}")
        if library.get("no_default_features") is False:
            lines.append("  - no-default-features = false: not checked")
        for item in library.get("exclusions", []):
            lines.append(f"  - excluded {item['feature']}: {item['reason']}")
    return "\n".join(lines) + "\n"


def _mismatch(library: Json, candidate_digest: str, package: Json) -> str | None:
    """Return why the evidence for one library does not fit its archive."""
    if library["verdict"] != "pass":
        return f"did not pass ({library['verdict']})"
    if library.get("sha256") != candidate_digest:
        return "was checked from an archive with another digest"
    declaration = parse_declaration(package)
    if declaration is None:
        return "declares no consumer check"
    expected = [
        (s.name, list(s.features), s.default_features, "pass")
        for s in declaration.selections
    ]
    found = [
        (s["name"], s["features"], s["default_features"], s["verdict"])
        for s in library["selections"]
    ]
    if found != expected:
        return "was checked with other feature selections"
    toolchain = exact_toolchain(package["rust_version"] or "0")
    if any(s["toolchain"] != toolchain for s in library["selections"]):
        return f"was not checked on Rust {toolchain}"
    return None


def admit(report: Json, directory: Path, cargo: Cargo, work: Path) -> list[str]:
    """Return why *report* does not admit the archives in *directory*.

    An empty list admits them. The release job packages again just before
    upload and calls this, so a different archive is never published on
    earlier evidence.
    """
    if report.get("schema_version") != 1 or report.get("source") != "candidate":
        return ["the report is not a candidate report of a known schema"]
    if report.get("verdict") != "pass":
        return ["the report did not pass"]
    archives = sorted(directory.glob("*.crate"))
    candidates = load_candidates(cargo, archives, work / "admitted")
    libraries = {name: c for name, c in candidates.items() if is_library(c.package)}
    checked = {entry["name"]: entry for entry in report["libraries"]}
    problems = [
        f"{name} is in the archives or the report but not both"
        for name in sorted(set(libraries) ^ set(checked))
    ]
    for archive in archives:
        name = next(c.name for c in candidates.values() if c.sha256 == digest(archive))
        if name in libraries and name in checked:
            reason = _mismatch(
                checked[name], libraries[name].sha256, libraries[name].package
            )
            if reason:
                problems.append(f"{name} {reason}")
    if not libraries:
        message = "there is no library to admit"
        raise FreshConsumerError(message)
    return problems
