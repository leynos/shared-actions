"""Frozen-target consumers exercised through their build and package entrypoints."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import os
import sys
import typing as typ
from pathlib import Path

import _packaging_utils as pkg_utils
import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dc.dataclass(frozen=True)
class _Command:
    """Record an executable and its bound arguments without resolving a tool."""

    argv: tuple[str, ...]

    def __getitem__(self, arguments: object) -> _Command:
        """Return a command with the supplied arguments appended."""
        values = arguments if isinstance(arguments, tuple) else (arguments,)
        return _Command((*self.argv, *(str(value) for value in values)))


class _ChildEnvironment(dict[str, str]):
    """Scope command environment values inside the tool double."""

    @contextlib.contextmanager
    def __call__(self, **updates: str) -> cabc.Iterator[None]:
        """Restore the previous child mapping after the consumer leaves its scope."""
        previous = self.copy()
        self.update(updates)
        try:
            yield
        finally:
            self.clear()
            self.update(previous)


class _LocalCommands:
    """Model command construction and child scopes without changing the process."""

    def __init__(self) -> None:
        """Start with inherited child controls and no active working directory."""
        self.env = _ChildEnvironment(
            CARGO_TARGET_DIR="snapshot-target",
            CROSS_CONTAINER_ENGINE="snapshot-engine",
            SNAPSHOT_ONLY="retained",
        )
        self.directory: Path | None = None

    def __getitem__(self, executable: str) -> _Command:
        """Build a command record without invoking executable lookup."""
        return _Command((executable,))

    @contextlib.contextmanager
    def cwd(self, directory: Path) -> cabc.Iterator[None]:
        """Scope the directory observed by the simulated child command."""
        previous = self.directory
        self.directory = directory
        try:
            yield
        finally:
            self.directory = previous


@dc.dataclass(frozen=True)
class _Invocation:
    """Snapshot the arguments, child environment and cwd at a tool boundary."""

    argv: tuple[str, ...]
    environment: dict[str, str]
    directory: Path


class _ConsumerTools:
    """Simulate tool outputs only under the test's frozen external target."""

    def __init__(self, project: pkg_utils.PackagingProject) -> None:
        """Keep the project, isolated command state and observed invocations."""
        self.project = project
        self.local = _LocalCommands()
        self.calls: list[_Invocation] = []
        self.man_directory = (
            Path("generated-man") / pkg_utils.DEFAULT_TARGET / "release"
        )

    def _child_path(self, value: str) -> Path:
        """Resolve tool input relative to the consumer's child working directory."""
        directory = self.local.directory
        assert directory is not None, (
            "The consumer must enter its child working directory"
        )
        path = Path(value)
        return path if path.is_absolute() else directory / path

    def _write_man_page(self, environment: cabc.Mapping[str, str]) -> None:
        """Create the build-script output at the received child Cargo target."""
        root = self._child_path(environment.get("CARGO_TARGET_DIR", "target"))
        if root != self.project.target_root:
            pytest.fail(
                "The build child did not receive the frozen external Cargo target"
            )
        man_page = (
            root / self.man_directory / (pkg_utils.DEFAULT_CONFIG.bin_name + ".1")
        )
        man_page.parent.mkdir(parents=True)
        man_page.write_text("generated manual", encoding="utf-8")

    def _write_package(self, environment: cabc.Mapping[str, str]) -> None:
        """Package the binary selected by the received INPUT_BINARY_DIR."""
        root = self._child_path(environment["INPUT_BINARY_DIR"])
        if root != self.project.target_root:
            pytest.fail(
                "The package child did not receive the frozen external binary root"
            )
        config = pkg_utils.DEFAULT_CONFIG
        binary = root / pkg_utils.DEFAULT_TARGET / "release" / config.bin_name
        output = self._child_path("dist")
        output.mkdir(exist_ok=True)
        package = output / f"{config.name}_{config.version}-{config.release}_unit.deb"
        package.write_bytes(binary.read_bytes())

    def run(
        self, command: _Command, *, env: cabc.Mapping[str, str] | None = None
    ) -> str:
        """Observe actual consumer commands and provide their small file outputs."""
        directory = self.local.directory
        assert directory is not None, "Tools must run inside the project directory"
        environment = dict(self.local.env if env is None else env)
        self.calls.append(_Invocation(command.argv, environment, directory))
        if command.argv[0] == "rustup":
            return ""
        if command.argv[0] == sys.executable:
            self._write_man_page(environment)
            return ""
        if command.argv[0] == "uv":
            self._write_package(environment)
            return ""
        pytest.fail("The consumer invoked an unexpected external tool")

    def package(
        self,
        project: pkg_utils.PackagingProject,
        env: cabc.Mapping[str, str],
        _lookup: cabc.Callable[[str], str | None],
    ) -> str:
        """Observe the explicit package-child transport using the same recorder."""
        return self.run(
            self.local["uv"]["run", project.package_script.as_posix()], env=env
        )


@contextlib.contextmanager
def _available_nfpm(
    project_dir: Path, _version: str | cabc.Callable[[], str], **_dependencies: object
) -> cabc.Iterator[Path]:
    """Supply the packaging prerequisite without installing tools or changing PATH."""
    yield project_dir / "nfpm"


@pytest.fixture
def consumer_project(tmp_path: Path) -> pkg_utils.PackagingProject:
    """Describe separate source and output roots containing no compiled artefacts.

    Parameters
    ----------
    tmp_path : Path
        Isolated test directory receiving tiny synthetic source/output files.

    Returns
    -------
    PackagingProject
        Source metadata with a distinct frozen external output root.
    """
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    return pkg_utils.PackagingProject(
        project_dir=project_dir,
        build_script=project_dir / "build.py",
        package_script=project_dir / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
        target_root=tmp_path / "frozen-output",
    )


@pytest.fixture
def consumer_tools(
    consumer_project: pkg_utils.PackagingProject, monkeypatch: pytest.MonkeyPatch
) -> _ConsumerTools:
    """Replace tool boundaries while retaining both real consumer functions.

    Parameters
    ----------
    consumer_project : PackagingProject
        Synthetic project whose external root receives controlled tool outputs.
    monkeypatch : pytest.MonkeyPatch
        Restores replaced command/provisioning boundaries after the test.

    Returns
    -------
    _ConsumerTools
        Observer that records injected child arguments, environment and outputs.
    """
    tools = _ConsumerTools(consumer_project)
    monkeypatch.setattr(pkg_utils, "local", tools.local)
    monkeypatch.setattr(pkg_utils, "run_cmd", tools.run)
    monkeypatch.setattr(pkg_utils, "_run_package_child", tools.package)
    monkeypatch.setattr(pkg_utils, "_toolchain_install_lock", contextlib.nullcontext)
    monkeypatch.setattr(pkg_utils, "ensure_nfpm", _available_nfpm)
    return tools


def _assert_parent_unchanged(
    before: dict[str, str], child_before: dict[str, str], tools: _ConsumerTools
) -> None:
    """Check parent isolation without exposing environment values in failure output."""
    changed = dict(os.environ) != before
    assert not changed, "The consumer changed the parent process environment"
    assert tools.local.env == child_before, (
        "Child environment scope must restore captured values"
    )
    assert tools.local.directory is None, "Child working directory must leave its scope"


def _assert_build_child_routing(
    child: _Invocation,
    project: pkg_utils.PackagingProject,
    environment: dict[str, str],
) -> None:
    """Check build arguments and copied controls at the child command boundary."""
    assert child.argv == (
        sys.executable,
        project.build_script.as_posix(),
        pkg_utils.DEFAULT_TARGET,
    ), "Build child must run the requested script and target"
    assert child.directory == project.project_dir, (
        "Build child must use its source directory"
    )
    assert child.environment["CARGO_TARGET_DIR"] == str(project.target_root), (
        "Build child must receive the frozen Cargo root"
    )
    assert child.environment["CROSS_CONTAINER_ENGINE"] == "podman", (
        "Packaging build must explicitly select Podman"
    )
    assert child.environment["INJECTED_ONLY"] == "retained", (
        "Injected controls must reach the build child"
    )
    assert "SNAPSHOT_ONLY" not in child.environment, (
        "Build must not read an implicit Plumbum snapshot"
    )
    for key in ("RUSTC_WRAPPER", "RUSTDOC", "CARGO_HOME"):
        assert child.environment[key] == environment[key], (
            f"Injected {key} must remain unchanged"
        )


@pytest.mark.parametrize(
    "man_directory",
    [
        Path("generated-man") / pkg_utils.DEFAULT_TARGET / "release",
        Path(pkg_utils.DEFAULT_TARGET)
        / "release"
        / "build"
        / (pkg_utils.DEFAULT_CONFIG.name + "-unit")
        / "out",
    ],
    ids=["stable-man-page", "legacy-build-output"],
)
def test_build_consumer_routes_cargo_and_man_page_to_frozen_external_root(
    consumer_project: pkg_utils.PackagingProject,
    consumer_tools: _ConsumerTools,
    man_directory: Path,
) -> None:
    """The actual build consumer supplies the child target and finds its man page.

    Parameters
    ----------
    consumer_project : PackagingProject
        Synthetic cloned source with a frozen external target.
    consumer_tools : _ConsumerTools
        Tool-independent observer for both actual build commands.
    man_directory : Path
        Stable or legacy generated-man-page layout emitted by the build double.
    """
    before = dict(os.environ)
    child_before = consumer_tools.local.env.copy()
    consumer_tools.man_directory = man_directory
    environment = {
        "CARGO_TARGET_DIR": "inherited-target",
        "CROSS_CONTAINER_ENGINE": "docker",
        "RUSTC_WRAPPER": "/managed/rustc",
        "RUSTDOC": "/managed/rustdoc",
        "CARGO_HOME": "/shared/cargo",
        "INJECTED_ONLY": "retained",
    }
    environment_before = environment.copy()

    build = pkg_utils.build_release_artefacts(
        consumer_project, pkg_utils.DEFAULT_TARGET, environment=environment
    )

    child = consumer_tools.calls[-1]
    root = consumer_project.target_root
    assert root is not None, "Consumer fixture must provide a frozen target"
    _assert_build_child_routing(child, consumer_project, environment_before)
    assert consumer_tools.calls[0].environment == environment_before, (
        "Rustup must receive the captured environment"
    )
    assert environment == environment_before, "Build must not mutate injected controls"
    assert build.man_page == root / man_directory / (
        pkg_utils.DEFAULT_CONFIG.bin_name + ".1"
    ), "Man-page lookup must use the frozen root"
    assert build.man_page.read_text(encoding="utf-8") == "generated manual", (
        "Lookup must return the actual generated man page"
    )
    assert not (consumer_project.project_dir / "target").exists(), (
        "Build must not create clone-local targets"
    )
    _assert_parent_unchanged(before, child_before, consumer_tools)


def test_package_consumer_reads_binary_from_frozen_external_root(
    consumer_project: pkg_utils.PackagingProject, consumer_tools: _ConsumerTools
) -> None:
    """The actual package consumer supplies the frozen root to its child script.

    Parameters
    ----------
    consumer_project : PackagingProject
        Synthetic project with a binary present only under its external root.
    consumer_tools : _ConsumerTools
        Tool-independent observer that packages the selected binary bytes.
    """
    root = consumer_project.target_root
    assert root is not None, "Consumer fixture must provide a frozen target"
    config = pkg_utils.DEFAULT_CONFIG
    binary = root / pkg_utils.DEFAULT_TARGET / "release" / config.bin_name
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"external executable")
    man_page = consumer_project.project_dir / "manual.1"
    man_page.write_text("manual", encoding="utf-8")
    build = pkg_utils.BuildArtefacts(target=pkg_utils.DEFAULT_TARGET, man_page=man_page)
    before = dict(os.environ)
    child_before = consumer_tools.local.env.copy()

    packages = pkg_utils.package_project(
        consumer_project,
        build,
        environment=pkg_utils.PackagingEnvironment(
            dict(os.environ),
            lambda _name: "nfpm",
        ),
        request=pkg_utils.PackagingRequest(config),
    )

    child = consumer_tools.calls[-1]
    assert child.argv == ("uv", "run", consumer_project.package_script.as_posix()), (
        "Package child must run the requested script"
    )
    assert child.directory == consumer_project.project_dir, (
        "Package child must use its source directory"
    )
    assert child.environment["INPUT_BINARY_DIR"] == str(root), (
        "Package child must receive the frozen binary root"
    )
    assert packages["deb"].read_bytes() == b"external executable", (
        "Package output must contain the selected binary bytes"
    )
    assert not (consumer_project.project_dir / "target").exists(), (
        "Package lookup must not create clone-local targets"
    )
    _assert_parent_unchanged(before, child_before, consumer_tools)
