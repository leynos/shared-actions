"""Read a resolved consumer graph: where packages came from and what they need."""

from __future__ import annotations

import json
import typing as typ

from fc_model import CRATES_IO_SOURCES, version_tuple

if typ.TYPE_CHECKING:
    from fc_manifest import Subject
    from fc_model import Json


def _dependencies(graph: Json) -> list[Json]:
    """Return every resolved package except the consumer itself."""
    root = graph["resolve"]["root"]
    return [p for p in graph["packages"] if p["id"] != root]


def _is_candidate(package: Json, subject: Subject) -> bool:
    """Return whether *package* is the candidate offered under its name."""
    source = package["source"] or ""
    offered = subject.release[package["name"]]
    return (
        source.startswith(f"git+{subject.repository}") and package["version"] == offered
    )


def _source_problem(package: Json, subject: Subject) -> str | None:
    """Return why one package's source is not an allowed one."""
    name, version, source = package["name"], package["version"], package["source"]
    if name not in subject.release:
        allowed = source in CRATES_IO_SOURCES
        return (
            None if allowed else f"{name} {version} came from {source}, not crates.io"
        )
    if _is_candidate(package, subject):
        return None
    return (
        f"{name} {version} came from {source}, not the candidate "
        f"{subject.release[name]}"
    )


def check_graph(graph: Json, subject: Subject) -> list[str]:
    """Return every way the graph differs from the only allowed substitution.

    Cargo only warns about a patch it did not use, so the sources are read back
    from the resolved graph.
    """
    found = (_source_problem(p, subject) for p in _dependencies(graph))
    problems = [problem for problem in found if problem]
    if not any(p["name"] == subject.name for p in graph["packages"]):
        problems.append(f"{subject.name} is not in the resolved graph")
    return problems


def _entry(package: Json, features: typ.Mapping[str, list[str]]) -> Json:
    """Describe one resolved package."""
    return {
        "name": package["name"],
        "version": package["version"],
        "rust_version": package["rust_version"],
        "source": package["source"],
        "features": sorted(features.get(package["id"], [])),
    }


def resolved_packages(graph: Json) -> list[Json]:
    """Return each resolved package with its source and enabled features."""
    features = {node["id"]: node["features"] for node in graph["resolve"]["nodes"]}
    return sorted(
        (_entry(p, features) for p in _dependencies(graph)),
        key=lambda p: (p["name"], p["version"]),
    )


def _edges(node: Json) -> list[str]:
    """Return what a node depends on outside development."""
    return [
        dependency["pkg"]
        for dependency in node["deps"]
        if any(kind["kind"] != "dev" for kind in dependency["dep_kinds"])
    ]


def _parents(graph: Json) -> dict[str, str | None]:
    """Map each reachable package to the one that reaches it first."""
    nodes = {node["id"]: node for node in graph["resolve"]["nodes"]}
    root = graph["resolve"]["root"]
    parents: dict[str, str | None] = {root: None}
    queue = [root]
    for current in queue:
        fresh = [child for child in _edges(nodes[current]) if child not in parents]
        parents.update(dict.fromkeys(fresh, current))
        queue.extend(fresh)
    return parents


def dependency_path(graph: Json, target: str) -> list[str]:
    """Return the shortest chain of packages from the consumer to *target*."""
    labels = {p["id"]: f"{p['name']} {p['version']}" for p in graph["packages"]}
    parents = _parents(graph)
    chain = [target]
    while parent := parents.get(chain[-1]):
        chain.append(parent)
    return [labels[i] for i in reversed(chain)]


def _culprit(graph: Json, package: Json) -> Json:
    """Name a package, its declared compiler and how it got in."""
    return {
        "name": package["name"],
        "version": package["version"],
        "rust_version": package["rust_version"],
        "path": dependency_path(graph, package["id"]),
    }


def _needs_newer(package: Json, floor: str) -> bool:
    """Return whether *package* declares a newer compiler than *floor*."""
    declared = package["rust_version"]
    return bool(declared) and version_tuple(declared) > version_tuple(floor)


def offenders(graph: Json, floor: str) -> list[Json]:
    """Return the resolved packages that declare a newer compiler than *floor*."""
    return [_culprit(graph, p) for p in _dependencies(graph) if _needs_newer(p, floor)]


def _compiler_error(line: str) -> tuple[str, str] | None:
    """Return the package and text of one compiler error message."""
    if not line.startswith("{"):
        return None
    message = json.loads(line)
    if message.get("reason") != "compiler-message":
        return None
    if message["message"]["level"] != "error":
        return None
    return message["package_id"], message["message"]["message"]


def compiler_failures(graph: Json, output: str) -> list[Json]:
    """Return the packages the compiler rejected, from Cargo's JSON messages."""
    packages = {p["id"]: p for p in graph["packages"]}
    first: dict[str, str] = {}
    for found in filter(None, map(_compiler_error, output.splitlines())):
        first.setdefault(*found)
    return [
        _culprit(graph, packages[package]) | {"error": text}
        for package, text in first.items()
        if package in packages
    ]
