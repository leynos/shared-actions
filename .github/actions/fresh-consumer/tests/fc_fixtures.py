"""A synthetic crates.io and a two-crate candidate workspace.

`jm5fx-floor` 1.1.0 declares a compiler no toolchain satisfies, so a resolver-2
consumer of the candidate picks it and a rust-version-aware one does not. No
network access and no published crate is involved.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import typing as typ
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from fc_check import Runtime
from fc_toolchain import Toolchain, clean_environment

TOO_NEW = "1.999"


def host_toolchain() -> Toolchain | None:
    """Find the host's Cargo.

    Returns
    -------
    Toolchain | None
        The toolchain, or ``None`` when rustup cannot name one.
    """
    rustup = shutil.which("rustup")
    if rustup is None:
        return None
    found = subprocess.run(  # noqa: S603,TID251 - test probe of the host toolchain
        [rustup, "which", "cargo"], capture_output=True, text=True, check=False
    )
    if found.returncode != 0:
        return None
    cargo = Path(found.stdout.strip())
    reported = subprocess.run(  # noqa: S603,TID251 - test probe of the host toolchain
        [str(cargo), "--version"], capture_output=True, text=True, check=True
    )
    return Toolchain(reported.stdout.split()[1].split("-")[0], cargo)


class Fixture(typ.NamedTuple):
    """The synthetic registry, its candidate workspace and a runtime.

    Attributes
    ----------
    root:
        The fixture's directory.
    workspace:
        The candidate workspace.
    runtime:
        A runtime that sees the synthetic registry.
    host:
        The toolchain used for every release.
    """

    root: Path
    workspace: Path
    runtime: Runtime
    host: Toolchain


def _write(path: Path, text: str) -> None:
    """Write *text*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _cargo_package(host: Toolchain, directory: Path, home: Path) -> Path:
    """Package the crate in *directory* and return its archive."""
    subprocess.run(  # noqa: S603,TID251 - builds a fixture archive
        [
            str(host.cargo),
            "package",
            "--no-verify",
            "--exclude-lockfile",
            "--allow-dirty",
        ],
        cwd=directory,
        env=clean_environment(dict(__import__("os").environ), home, host),
        capture_output=True,
        check=True,
    )
    (archive,) = (directory / "target" / "package").glob("*.crate")
    return archive


class Registry(typ.NamedTuple):
    """Where the synthetic registry is, and the Cargo that fills it.

    Attributes
    ----------
    host:
        The Cargo that packages fixtures.
    root:
        Where their sources go.
    path:
        The registry.
    """

    host: Toolchain
    root: Path
    path: Path


class Crate(typ.NamedTuple):
    """One version to publish to the synthetic registry.

    Attributes
    ----------
    name, version, rust:
        Its identity and floor.
    manifest_tail:
        Extra manifest text.
    """

    name: str
    version: str
    rust: str
    manifest_tail: str = ""


def _publish(target: Registry, crate: Crate) -> None:
    """Add one crate version to the synthetic registry."""
    host, root, registry = target
    name, version, rust, manifest_tail = crate
    source = root / "published" / f"{name}-{version}"
    _write(
        source / "Cargo.toml",
        f'[package]\nname = "{name}"\nversion = "{version}"\n'
        f'edition = "2021"\nrust-version = "{rust}"\nlicense = "ISC"\n'
        f'description = "fixture"\n{manifest_tail}',
    )
    _write(source / "src" / "lib.rs", "pub fn floor() -> u32 { 1 }\n")
    _write(
        source / "consumer" / "canary.rs",
        "fn main() {\n    assert_eq!(jm5fx_solo::floor(), 1);\n}\n",
    )
    archive = _cargo_package(host, source, root / "fixture-home")
    shutil.copy(archive, registry / archive.name)
    entry = {
        "name": name,
        "vers": version,
        "rust_version": rust,
        "deps": [],
        "features": {},
        "yanked": False,
        "cksum": hashlib.sha256(archive.read_bytes()).hexdigest(),
    }
    index = registry / "index" / "jm" / "5f" / name
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


class Member(typ.NamedTuple):
    """One candidate workspace member.

    Attributes
    ----------
    name, body, canary:
        Its name suffix, extra manifest text and canary source.
    siblings:
        The `siblings` array.
    """

    name: str
    body: str
    canary: str
    siblings: str = "[]"


def _member(workspace: Path, floor: str, member: Member) -> None:
    """Write one workspace member with its declaration and canary."""
    name, body, canary, siblings = member
    _write(
        workspace / name / "Cargo.toml",
        f'[package]\nname = "jm5fx-{name}"\nversion = "0.2.0"\n'
        f'edition = "2021"\nrust-version = "{floor}"\nlicense = "ISC"\n'
        'description = "fixture"\n'
        '[package.metadata.df12.consumer]\ncanary = "consumer/canary.rs"\n'
        "no-default-features = false\n"
        f"siblings = {siblings}\n"
        # A deny lint this compiler does not know: fatal to local code, capped
        # for a dependency. A passing check proves the candidate is capped.
        f'[lints.rust]\nunknown_lints = "deny"\n{body}',
    )
    _write(
        workspace / name / "src" / "lib.rs",
        "#![allow(jm5_lint_from_a_newer_compiler)]\npub fn value() -> u32 { 1 }\n",
    )
    _write(workspace / name / "consumer" / "canary.rs", canary)


def build_fixture(
    root: Path, host: Toolchain, *, requirement: str, canary: str | None = None
) -> Fixture:
    """Create the registry and a candidate workspace.

    Parameters
    ----------
    root:
        An empty directory.
    host:
        The toolchain to use.
    requirement:
        The candidate's requirement on `jm5fx-floor`.
    canary:
        A canary to use instead of the one that calls the library.

    Returns
    -------
    Fixture
        The registry, workspace and runtime.
    """
    registry = root / "registry"
    (registry / "index").mkdir(parents=True)
    target = Registry(host, root, registry)
    _publish(target, Crate("jm5fx-floor", "1.0.0", "1.70"))
    _publish(target, Crate("jm5fx-floor", "1.1.0", TOO_NEW))
    # A published library with a declaration, for the registry source.
    declared = (
        '[package.metadata.df12.consumer]\ncanary = "consumer/canary.rs"\n'
        "no-default-features = false\n"
    )
    _publish(target, Crate("jm5fx-solo", "1.0.0", host.version, declared))
    _publish(target, Crate("jm5fx-solo", "1.1.0", host.version, declared))
    workspace = root / "workspace"
    _write(
        workspace / "Cargo.toml",
        '[workspace]\nmembers = ["core", "front"]\nresolver = "3"\n',
    )
    canary = canary or "fn main() {\n    assert_eq!(jm5fx_core::value(), 1);\n}\n"
    floor = f'[dependencies]\njm5fx-floor = "{requirement}"\n'
    _member(workspace, host.version, Member("core", floor, canary))
    core = '[dependencies]\njm5fx-core = { path = "../core", version = "0.2.0" }\n'
    # The consumer of `front` also names `core`, as it would a macro crate.
    direct = canary.replace("jm5fx_core", "jm5fx_front")
    direct += "const _: fn() -> u32 = jm5fx_core::value;\n"
    _member(
        workspace,
        host.version,
        Member("front", core, direct, siblings='["jm5fx-core"]'),
    )
    config = (
        '[source.crates-io]\nreplace-with = "synthetic"\n'
        f'[source.synthetic]\nlocal-registry = "{registry.as_posix()}"\n'
    )
    runtime = Runtime(
        root / "work",
        toolchain=lambda _version: host,
        packaging=host.version,
        test_config=config,
    )
    runtime.work.mkdir()
    runtime.prepare_cargo_home()
    return Fixture(root, workspace, runtime, host)
