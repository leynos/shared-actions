"""Build one library the way a new resolver-2 workspace would."""

from __future__ import annotations

import dataclasses as dc
import json
import os
import typing as typ

from fc_model import (
    CRATES_IO_SOURCES,
    FIRST_AWARE_CARGO,
    FIRST_EDITION_2024,
    FreshConsumerError,
    version_tuple,
)
from fc_toolchain import clean_environment, run

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fc_declaration import Declaration
    from fc_model import Json, Selection
    from fc_toolchain import Cargo

# No target selection: the consumer has one target, and selecting it by name
# would switch Cargo's own unused-dependency lint off.
_BUILD = ("rustc", "--locked", "--message-format=json")
# A canary that never names the library must fail. Cargo before 1.100 leaves
# that to the compiler lint, set here on the canary alone. Cargo 1.100 silences
# the compiler lint and reports it through its own, set in the manifest.
_LINT = ("--", "-D", "unused_crate_dependencies")
_MANIFEST_LINT = ("", "[lints.cargo]", 'unused_dependencies = "deny"')


@dc.dataclass(frozen=True)
class Subject:
    """The package under check and where its substitutes come from."""

    name: str
    version: str
    floor: str
    root: Path
    declaration: Declaration
    release: typ.Mapping[str, str] = dc.field(default_factory=dict)
    siblings: tuple[tuple[str, str], ...] = ()
    repository: str = ""


@dc.dataclass(frozen=True)
class Cargos:
    """The Cargos a check uses.

    `floor` resolves and builds. `control` resolves the resolver-3 comparison,
    and differs only when the floor predates rust-version-aware resolution.
    """

    floor: Cargo
    control: Cargo


def sibling_requirements(
    package: Json,
    names: tuple[str, ...],
    release: typ.Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    """Return the requirement the consumer places on each declared sibling."""
    if release:
        missing = sorted(set(names) - set(release))
        if missing:
            message = f"sibling not among the packages: {', '.join(missing)}"
            raise FreshConsumerError(message)
        return tuple((name, f"={release[name]}") for name in names)
    # A published release: what the library itself requires of the sibling,
    # or else the version released with it.
    required = {d["name"]: d["req"] for d in package["dependencies"] if not d["kind"]}
    return tuple((name, required.get(name, f"={package['version']}")) for name in names)


def _manifest(subject: Subject, selection: Selection, resolver: str) -> str:
    """Return the consumer workspace's manifest."""
    edition = "2024" if version_tuple(subject.floor) >= FIRST_EDITION_2024 else "2021"
    features = ", ".join(json.dumps(f) for f in selection.features)
    lines = [
        "[package]",
        'name = "fresh-consumer-canary"',
        'version = "0.0.0"',
        f'edition = "{edition}"',
        f'rust-version = "{subject.floor}"',
        f'resolver = "{resolver}"',
        "publish = false",
        "",
        "[workspace]",
        "",
        "[[bin]]",
        'name = "canary"',
        'path = "src/main.rs"',
        "",
        "[dependencies]",
        (
            f'{subject.name} = {{ version = "={subject.version}", '
            f"default-features = {str(selection.default_features).lower()}, "
            f"features = [{features}] }}"
        ),
    ]
    lines += [f"{name} = {json.dumps(req)}" for name, req in subject.siblings]
    for name, value in subject.declaration.dependencies:
        if name == subject.name or name in subject.release:
            message = f"canary dependency {name} is part of the release set"
            raise FreshConsumerError(message)
        lines.append(f"{name} = {value}")
    if subject.release:
        lines += ["", "[patch.crates-io]"]
        lines += [
            f'{name} = {{ git = "{subject.repository}" }}'
            for name in sorted(subject.release)
        ]
    return "\n".join([*lines, *_MANIFEST_LINT]) + "\n"


def _canary(subject: Subject, selection: Selection) -> str:
    """Return the canary source, read from inside the packaged crate."""
    path = (subject.root / selection.canary).resolve()
    if not path.is_relative_to(subject.root.resolve()) or not path.is_file():
        message = (
            f"{subject.name}: canary {selection.canary!r} is not a file in the "
            "packaged crate; add it to `package.include`"
        )
        raise FreshConsumerError(message)
    return path.read_text(encoding="utf-8")


def write_consumer(
    directory: Path,
    subject: Subject,
    selection: Selection,
    *,
    resolver: str,
    policy: str,
) -> None:
    """Create a consumer workspace with no lockfile."""
    for parent in directory.resolve().parents:
        if any((parent / ".cargo" / n).exists() for n in ("config", "config.toml")):
            message = f"Cargo configuration in {parent} would reach the consumer"
            raise FreshConsumerError(message)
    (directory / "src").mkdir(parents=True)
    (directory / ".cargo").mkdir()
    (directory / "Cargo.toml").write_text(
        _manifest(subject, selection, resolver), encoding="utf-8"
    )
    (directory / ".cargo" / "config.toml").write_text(
        f'[resolver]\nincompatible-rust-versions = "{policy}"\n',
        encoding="utf-8",
    )
    (directory / "src" / "main.rs").write_text(
        _canary(subject, selection), encoding="utf-8"
    )


def resolve(cargo: Cargo, directory: Path) -> Json | str:
    """Lock the consumer and return its graph, or Cargo's error text."""
    for arguments in (
        ("generate-lockfile",),
        ("metadata", "--format-version", "1", "--locked"),
    ):
        result = cargo(directory, *arguments)
        if result.returncode != 0:
            return result.stderr.strip()[-3000:]
    return json.loads(result.stdout)


def check_graph(graph: Json, subject: Subject) -> list[str]:
    """Return every way the graph differs from the only allowed substitution.

    Cargo only warns about a patch it did not use, so the sources are read back
    from the resolved graph.
    """
    problems = []
    seen = False
    root = graph["resolve"]["root"]
    for package in graph["packages"]:
        name, version = package["name"], package["version"]
        source = package["source"]
        seen = seen or name == subject.name
        if package["id"] == root:
            continue
        if name in subject.release:
            expected = f"git+{subject.repository}"
            if version != subject.release[name] or not (source or "").startswith(
                expected
            ):
                problems.append(
                    f"{name} {version} came from {source}, not the candidate "
                    f"{subject.release[name]}"
                )
        elif source not in CRATES_IO_SOURCES:
            problems.append(f"{name} {version} came from {source}, not crates.io")
    if not seen:
        problems.append(f"{subject.name} is not in the resolved graph")
    return problems


def resolved_packages(graph: Json) -> list[Json]:
    """Return each resolved package with its source and enabled features."""
    features = {node["id"]: node["features"] for node in graph["resolve"]["nodes"]}
    return sorted(
        (
            {
                "name": p["name"],
                "version": p["version"],
                "rust_version": p["rust_version"],
                "source": p["source"],
                "features": sorted(features.get(p["id"], [])),
            }
            for p in graph["packages"]
            if p["id"] != graph["resolve"]["root"]
        ),
        key=lambda p: (p["name"], p["version"]),
    )


def dependency_path(graph: Json, target: str) -> list[str]:
    """Return the shortest chain of packages from the consumer to *target*."""
    nodes = {node["id"]: node for node in graph["resolve"]["nodes"]}
    labels = {p["id"]: f"{p['name']} {p['version']}" for p in graph["packages"]}
    root = graph["resolve"]["root"]
    queue = [[root]]
    seen = {root}
    for path in queue:
        if path[-1] == target:
            return [labels[i] for i in path]
        for dependency in nodes[path[-1]]["deps"]:
            child = dependency["pkg"]
            if child not in seen and any(
                kind["kind"] != "dev" for kind in dependency["dep_kinds"]
            ):
                seen.add(child)
                queue.append([*path, child])
    return [labels[target]]


def offenders(graph: Json, floor: str) -> list[Json]:
    """Return the resolved packages that declare a newer compiler than *floor*."""
    limit = version_tuple(floor)
    return [
        {
            "name": p["name"],
            "version": p["version"],
            "rust_version": p["rust_version"],
            "path": dependency_path(graph, p["id"]),
        }
        for p in graph["packages"]
        if p["id"] != graph["resolve"]["root"]
        and p["rust_version"]
        and version_tuple(p["rust_version"]) > limit
    ]


def compiler_failures(graph: Json, output: str) -> list[Json]:
    """Return the packages the compiler rejected, from Cargo's JSON messages."""
    packages = {p["id"]: p for p in graph["packages"]}
    failed: dict[str, Json] = {}
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        message = json.loads(line)
        if (
            message.get("reason") != "compiler-message"
            or message["message"]["level"] != "error"
        ):
            continue
        package = packages.get(message["package_id"])
        if package and package["id"] not in failed:
            failed[package["id"]] = {
                "name": package["name"],
                "version": package["version"],
                "rust_version": package["rust_version"],
                "path": dependency_path(graph, package["id"]),
                "error": message["message"]["message"],
            }
    return list(failed.values())


def build(
    cargo: Cargo, directory: Path, graph: Json, floor: str, *, execute: bool
) -> Json | None:
    """Build the canary, run it if asked, and describe any failure."""
    result = cargo(directory, *_BUILD, *_LINT)
    if result.returncode != 0:
        return {
            "stage": "build",
            "floor": floor,
            "too_new": offenders(graph, floor),
            "rejected": compiler_failures(graph, result.stdout),
            "message": result.stderr.strip()[-3000:],
        }
    if not execute:
        return None
    binary = (
        directory / "target" / "debug" / f"canary{'.exe' if os.name == 'nt' else ''}"
    )
    env = clean_environment(os.environ, cargo.cargo_home, cargo.toolchain)
    ran = run([str(binary)], directory, env)
    if ran.returncode == 0:
        return None
    return {
        "stage": "run",
        "floor": floor,
        "message": f"canary exited {ran.returncode}: {ran.stderr.strip()[-2000:]}",
    }


def _control(
    cargos: Cargos,
    directory: Path,
    subject: Subject,
    selection: Selection,
    *,
    build_it: bool,
) -> Json:
    """Resolve, and on request build, the same consumer with resolver 3."""
    write_consumer(
        directory,
        subject,
        selection,
        resolver="3",
        policy="fallback",
    )
    graph = resolve(cargos.control, directory)
    if isinstance(graph, str):
        return {"resolved": False, "message": graph, "built": False}
    report = {
        "resolved": True,
        "packages": resolved_packages(graph),
        "too_new": offenders(graph, subject.floor),
        "built": build_it,
    }
    if build_it:
        report["failure"] = build(
            cargos.floor, directory, graph, subject.floor, execute=False
        )
    return report


def check_selection(
    cargos: Cargos, work: Path, subject: Subject, selection: Selection
) -> Json:
    """Check one feature selection and report it with its resolver-3 control."""
    directory = work / "consumer"
    write_consumer(
        directory,
        subject,
        selection,
        resolver="2",
        policy="allow",
    )
    report: Json = {
        "name": selection.name,
        "features": list(selection.features),
        "default_features": selection.default_features,
        "run": selection.run,
        "toolchain": cargos.floor.toolchain.version,
        "packages": [],
        "substitutions": [],
    }
    graph = resolve(cargos.floor, directory)
    if isinstance(graph, str):
        failure: Json | None = {"stage": "resolve", "message": graph}
    else:
        report["packages"] = resolved_packages(graph)
        report["substitutions"] = [
            p for p in report["packages"] if p["name"] in subject.release
        ]
        problems = check_graph(graph, subject)
        failure = (
            {"stage": "substitution", "message": "; ".join(problems)}
            if problems
            else build(
                cargos.floor,
                directory,
                graph,
                subject.floor,
                execute=selection.run,
            )
        )
    report["control"] = _control(
        cargos,
        work / "control",
        subject,
        selection,
        build_it=failure is not None,
    )
    report["failure"] = failure
    report["verdict"] = "pass" if failure is None else "fail"
    return report


def needs_newer_control(floor: str) -> bool:
    """Return whether the floor's Cargo cannot resolve the resolver-3 control."""
    return version_tuple(floor) < FIRST_AWARE_CARGO
