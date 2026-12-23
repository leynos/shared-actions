"""Render a report for a person."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from fc_model import Json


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
    failure = selection["failure"]
    note = ""
    if not selection["run"]:
        note = " (run = false)" if failure else " (built, not run: run = false)"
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
    """Render the report for the job summary.

    Parameters
    ----------
    report:
        A report from `check`.

    Returns
    -------
    str
        Markdown.
    """
    lines = [f"## Fresh consumer ({report['source']}): {report['verdict']}", ""]
    if skipped := report.get("skipped"):
        lines.append(f"Skipped: {skipped}.")
    for library in report["libraries"]:
        lines += _library_lines(library)
    return "\n".join(lines) + "\n"
