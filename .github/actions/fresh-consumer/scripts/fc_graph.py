"""Read a resolved graph: where packages came from and what they need."""

from __future__ import annotations

import typing as typ

from fc_model import CRATES_IO_SOURCES, version_tuple

if typ.TYPE_CHECKING:
    from fc_manifest import Subject
    from fc_model import Json
    from fc_records import CompilerError, Graph, Package


def _is_candidate(package: Package, subject: Subject) -> bool:
    """Return whether *package* is the candidate offered under its name."""
    source = package.source or ""
    offered = subject.release[package.name]
    return source.startswith(f"git+{subject.repository}") and package.version == offered


def _source_problem(package: Package, subject: Subject) -> str | None:
    """Return why one package's source is not an allowed one."""
    origin = f"{package.name} {package.version} came from {package.source}"
    if package.name not in subject.release:
        allowed = package.source in CRATES_IO_SOURCES
        return None if allowed else f"{origin}, not crates.io"
    if _is_candidate(package, subject):
        return None
    return f"{origin}, not the candidate {subject.release[package.name]}"


def check_graph(graph: Graph, subject: Subject) -> list[str]:
    """Compare a graph with the only allowed substitution.

    Cargo only warns about a patch it did not use, so the sources are read back
    from the resolved graph.

    Parameters
    ----------
    graph:
        The consumer's graph.
    subject:
        The package under check and its release set.

    Returns
    -------
    list[str]
        Every difference; empty when there is none.
    """
    found = (_source_problem(p, subject) for p in graph.dependencies)
    problems = [problem for problem in found if problem]
    if not any(p.name == subject.name for p in graph.dependencies):
        problems.append(f"{subject.name} is not in the resolved graph")
    return problems


def _entry(graph: Graph, package: Package) -> Json:
    """Describe one resolved package."""
    return {
        "name": package.name,
        "version": package.version,
        "rust_version": package.rust_version,
        "source": package.source,
        "features": sorted(graph.nodes[package.identity].features),
    }


def resolved_packages(graph: Graph) -> list[Json]:
    """Describe each resolved package.

    Parameters
    ----------
    graph:
        The consumer's graph.

    Returns
    -------
    list[Json]
        Name, version, floor, source and enabled features, sorted by name.
    """
    return sorted(
        (_entry(graph, p) for p in graph.dependencies),
        key=lambda p: (p["name"], p["version"]),
    )


def _parents(graph: Graph) -> dict[str, str | None]:
    """Map each reachable package to the one that reaches it first."""
    parents: dict[str, str | None] = {graph.root: None}
    queue = [graph.root]
    for current in queue:
        fresh = [c for c in graph.nodes[current].needs if c not in parents]
        parents.update(dict.fromkeys(fresh, current))
        queue.extend(fresh)
    return parents


def dependency_path(graph: Graph, target: str) -> list[str]:
    """Return the shortest chain of packages from the consumer to one of them.

    Parameters
    ----------
    graph:
        The consumer's graph.
    target:
        The package's identifier in the graph.

    Returns
    -------
    list[str]
        ``name version`` for each step, the target last.
    """
    parents = _parents(graph)
    chain = [target]
    while parent := parents.get(chain[-1]):
        chain.append(parent)
    packages = (graph.packages[i] for i in reversed(chain))
    return [f"{p.name} {p.version}" for p in packages]


def _culprit(graph: Graph, package: Package) -> Json:
    """Name a package, its declared compiler and how it got in."""
    return {
        "name": package.name,
        "version": package.version,
        "rust_version": package.rust_version,
        "path": dependency_path(graph, package.identity),
    }


def _needs_newer(package: Package, floor: str) -> bool:
    """Return whether *package* declares a newer compiler than *floor*."""
    declared = package.rust_version
    return bool(declared) and version_tuple(declared) > version_tuple(floor)


def offenders(graph: Graph, floor: str) -> list[Json]:
    """Name the resolved packages that declare a newer compiler than the floor.

    Parameters
    ----------
    graph:
        The consumer's graph.
    floor:
        The library's `rust-version`.

    Returns
    -------
    list[Json]
        Each with its declared version and dependency path.
    """
    return [_culprit(graph, p) for p in graph.dependencies if _needs_newer(p, floor)]


def compiler_failures(graph: Graph, errors: list[CompilerError]) -> list[Json]:
    """Name the packages the compiler rejected.

    Parameters
    ----------
    graph:
        The consumer's graph.
    errors:
        The compiler's errors.

    Returns
    -------
    list[Json]
        Each rejected package once, with its first error and dependency path.
    """
    first: dict[str, str] = {}
    for error in errors:
        first.setdefault(error.package, error.message)
    return [
        _culprit(graph, graph.packages[package]) | {"error": text}
        for package, text in first.items()
        if package in graph.packages
    ]
