"""Turn what Cargo prints into the check's records."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from fc_records import CompilerError, Dependency, Graph, Node, Package

if typ.TYPE_CHECKING:
    from fc_model import Json
    from fc_toolchain import Cargo


def _dependency(raw: Json) -> Dependency:
    """Read one declared dependency."""
    return Dependency(
        name=raw["name"],
        alias=raw.get("rename") or raw["name"],
        requirement=raw.get("req", "*"),
        optional=bool(raw.get("optional")),
        local=bool(raw.get("path")),
        kind=raw.get("kind"),
        target=raw.get("target"),
    )


def _consumer_table(raw: Json) -> object:
    """Return the raw consumer table, if the manifest has one.

    Cargo leaves package metadata free, so `df12` may belong to another tool
    and need not be a table.
    """
    metadata = raw.get("metadata")
    namespace = metadata.get("df12") if isinstance(metadata, dict) else None
    return namespace.get("consumer") if isinstance(namespace, dict) else None


def _publish(raw: Json) -> tuple[str, ...] | None:
    """Return the `publish` setting."""
    publish = raw.get("publish")
    return None if publish is None else tuple(publish)


def package_record(raw: Json) -> Package:
    """Read one package as `cargo metadata` describes it.

    Parameters
    ----------
    raw:
        An entry of the ``packages`` array.

    Returns
    -------
    Package
        The record.
    """
    manifest = raw.get("manifest_path")
    return Package(
        name=raw["name"],
        version=raw["version"],
        rust_version=raw.get("rust_version"),
        publish=_publish(raw),
        kinds=frozenset(k for t in raw.get("targets", []) for k in t["kind"]),
        features={n: tuple(e) for n, e in raw.get("features", {}).items()},
        dependencies=tuple(map(_dependency, raw.get("dependencies", []))),
        consumer=_consumer_table(raw),
        manifest=Path(manifest) if manifest else None,
        outside=tuple(filter(None, (raw.get("readme"), raw.get("license_file")))),
        source=raw.get("source"),
        identity=raw.get("id", raw["name"]),
    )


def _node(raw: Json) -> Node:
    """Read one entry of the resolved graph."""
    deps = raw.get("deps", [])
    return Node(
        features=tuple(raw.get("features", [])),
        needs=tuple(
            d["pkg"] for d in deps if any(k["kind"] != "dev" for k in d["dep_kinds"])
        ),
        direct=tuple(d["pkg"] for d in deps),
    )


def graph_record(output: str) -> Graph:
    """Read the resolved graph from `cargo metadata` output.

    Parameters
    ----------
    output:
        The JSON document, resolved for one root package.

    Returns
    -------
    Graph
        Packages and their edges.
    """
    raw = json.loads(output)
    packages = [package_record(p) for p in raw["packages"]]
    return Graph(
        root=raw["resolve"]["root"],
        packages={p.identity: p for p in packages},
        nodes={n["id"]: _node(n) for n in raw["resolve"]["nodes"]},
    )


def _compiler_error(line: str) -> CompilerError | None:
    """Read one line of Cargo's messages as a compiler error."""
    if not line.startswith("{"):
        return None
    message = json.loads(line)
    if message.get("reason") != "compiler-message":
        return None
    if message["message"]["level"] != "error":
        return None
    return CompilerError(message["package_id"], message["message"]["message"])


def compiler_errors(output: str) -> list[CompilerError]:
    """Read the compiler errors from Cargo's JSON messages.

    Parameters
    ----------
    output:
        Standard output of a build with ``--message-format=json``.

    Returns
    -------
    list[CompilerError]
        The errors, in order.
    """
    return list(filter(None, map(_compiler_error, output.splitlines())))


def workspace_packages(cargo: Cargo, manifest: Path, cwd: Path) -> list[Package]:
    """Return the workspace members that *manifest* belongs to.

    Parameters
    ----------
    cargo:
        The Cargo to ask.
    manifest:
        A manifest of the workspace.
    cwd:
        The directory Cargo runs from.

    Returns
    -------
    list[Package]
        Every member.

    Raises
    ------
    FreshConsumerError
        If Cargo cannot read the workspace.
    """
    output = cargo.require(
        cwd,
        "metadata",
        "--no-deps",
        "--format-version",
        "1",
        "--manifest-path",
        str(manifest),
    )
    return [package_record(p) for p in json.loads(output)["packages"]]
