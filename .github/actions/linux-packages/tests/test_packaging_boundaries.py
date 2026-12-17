"""Exercise packaging child environments and Polythene callback boundaries."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import typing as typ
from pathlib import Path
from types import SimpleNamespace

import _packaging_utils as pkg_utils

from test_support.polythene_facade import _Dependencies, make_polythene_facade

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    import pytest


class _Command:
    """Represent a command without invoking or resolving an external tool."""

    def __init__(self, argv: tuple[str, ...]) -> None:
        """Store the command words used by the package boundary observer."""
        self.argv = argv

    def __getitem__(self, arguments: object) -> _Command:
        """Return a command with the supplied arguments appended."""
        values = arguments if isinstance(arguments, tuple) else (arguments,)
        return _Command((*self.argv, *(str(value) for value in values)))


class _Environment(dict[str, str]):
    """Apply Plumbum-style environment overrides within a child scope."""

    @contextlib.contextmanager
    def __call__(self, **updates: str) -> cabc.Iterator[None]:
        """Restore the prior mapping when the command scope exits."""
        previous = self.copy()
        self.update(updates)
        try:
            yield
        finally:
            self.clear()
            self.update(previous)


class _Local:
    """Model Plumbum's environment, cwd and command-construction interfaces."""

    def __init__(self, environment: dict[str, str]) -> None:
        """Keep an isolated environment map and no active directory."""
        self.env = _Environment(environment)
        self.directory: Path | None = None

    def __getitem__(self, executable: str) -> _Command:
        """Build a command record without invoking executable lookup."""
        return _Command((executable,))

    @contextlib.contextmanager
    def cwd(self, directory: Path) -> cabc.Iterator[None]:
        """Expose the selected project directory while a child is observed."""
        previous = self.directory
        self.directory = directory
        try:
            yield
        finally:
            self.directory = previous


@contextlib.contextmanager
def _nfpm_path_scope(
    environment: dict[str, str], scoped_path: str
) -> cabc.Iterator[Path]:
    """Supply the nFPM-scoped process PATH without changing the test process."""
    original = environment["PATH"]
    environment["PATH"] = scoped_path
    try:
        yield Path("nfpm")
    finally:
        environment["PATH"] = original


@dc.dataclass(frozen=True, slots=True)
class _PackageCase:
    """Filesystem inputs and expected package controls for one child invocation."""

    project: pkg_utils.PackagingProject
    build: pkg_utils.BuildArtefacts
    config: pkg_utils.PackagingConfig
    frozen_inputs: dict[str, str]


def _package_case(tmp_path: Path) -> _PackageCase:
    """Prepare tiny source and man-page inputs with their frozen expected controls."""
    source = tmp_path / "sample"
    source.mkdir()
    root = tmp_path / "frozen-output"
    project = pkg_utils.PackagingProject(
        project_dir=source,
        build_script=source / "build.py",
        package_script=source / "package.py",
        polythene_command=pkg_utils.DEFAULT_POLYTHENE_COMMAND,
        target_root=root,
    )
    man_page = source / "manual.1"
    man_page.write_text("manual", encoding="utf-8")
    build = pkg_utils.BuildArtefacts(target="test-target", man_page=man_page)
    config = pkg_utils.DEFAULT_CONFIG
    frozen_inputs = {
        "INPUT_PACKAGE_NAME": config.name,
        "INPUT_BIN_NAME": config.bin_name,
        "INPUT_TARGET": build.target,
        "INPUT_VERSION": config.version,
        "INPUT_RELEASE": config.release,
        "INPUT_FORMATS": "deb",
        "INPUT_MAN_PATHS": man_page.as_posix(),
        "INPUT_MAN_SECTION": "1",
        "INPUT_BINARY_DIR": str(root),
        "INPUT_OUTDIR": "dist",
        "INPUT_CONFIG_PATH": "dist/nfpm.yaml",
    }
    return _PackageCase(project, build, config, frozen_inputs)


def _inherited_environments(
    frozen_inputs: cabc.Mapping[str, str],
) -> tuple[dict[str, str], dict[str, str]]:
    """Create colliding process and Plumbum snapshots without parent mutation."""
    process_environment = {
        "PATH": "process-path",
        "RUSTC_WRAPPER": "process-wrapper",
        "RUSTDOC": "process-rustdoc",
        "CUSTOM_PROCESS_CONTROL": "preserved",
        **dict.fromkeys(frozen_inputs, "stale-process-value"),
    }
    local_environment = {
        "PATH": "local-path",
        "RUSTC_WRAPPER": "local-wrapper",
        "RUSTDOC": "local-rustdoc",
        "CUSTOM_LOCAL_CONTROL": "retained",
        **dict.fromkeys(frozen_inputs, "stale-local-value"),
    }
    return process_environment, local_environment


def test_package_command_freezes_inputs_after_process_and_local_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Frozen package inputs win while fresh process controls and scoped PATH survive.

    Parameters
    ----------
    tmp_path : Path
        Isolated source and package output directory.
    monkeypatch : pytest.MonkeyPatch
        Replaces Plumbum, the process-environment view and nFPM provisioner.
    """
    case = _package_case(tmp_path)
    project, build, config = case.project, case.build, case.config
    source = project.project_dir
    frozen_inputs = case.frozen_inputs
    process_environment, local_environment = _inherited_environments(frozen_inputs)
    local_double = _Local(local_environment)
    calls: list[tuple[_Command, dict[str, str], Path]] = []

    def fake_run_cmd(command: _Command, *, env: cabc.Mapping[str, str]) -> str:
        """Record the explicit child environment and provide one package result."""
        assert local_double.directory == source, "Package child must use project cwd"
        calls.append((command, dict(env), local_double.directory))
        dist = source / "dist"
        dist.mkdir(exist_ok=True)
        package = dist / "rust-toy-app_0.1.0-1_boundary.deb"
        package.write_bytes(b"package")
        return ""

    @contextlib.contextmanager
    def fake_ensure_nfpm(_project_dir: Path, _version: object) -> cabc.Iterator[Path]:
        """Expose nFPM's scoped process PATH to the child invocation."""
        with _nfpm_path_scope(process_environment, "nfpm-tools:process-path"):
            yield Path("nfpm")

    monkeypatch.setattr(pkg_utils, "local", local_double)
    monkeypatch.setattr(pkg_utils, "os", SimpleNamespace(environ=process_environment))
    monkeypatch.setattr(pkg_utils, "run_cmd", fake_run_cmd)
    monkeypatch.setattr(pkg_utils, "ensure_nfpm", fake_ensure_nfpm)
    process_before = process_environment.copy()
    local_before = local_environment.copy()

    packages = pkg_utils.package_project(project, build, config=config)

    assert packages["deb"].read_bytes() == b"package", (
        "Package lookup must find the output created by the child"
    )
    assert len(calls) == 1, "A package request must execute exactly one package child"
    command, child_environment, child_cwd = calls[0]
    assert command.argv == ("uv", "run", project.package_script.as_posix()), (
        "Package invocation arguments must remain unchanged"
    )
    assert child_cwd == source, "Package execution must stay in the source directory"
    assert all(
        child_environment[key] == value for key, value in frozen_inputs.items()
    ), "Every frozen package input must override process and Plumbum values"
    assert child_environment["PATH"] == "nfpm-tools:process-path", (
        "The scoped nFPM path must retain the inherited process PATH"
    )
    assert child_environment["RUSTC_WRAPPER"] == "process-wrapper", (
        "The fresh process wrapper must override the stale Plumbum snapshot"
    )
    assert child_environment["RUSTDOC"] == "process-rustdoc", (
        "The fresh process rustdoc must override the stale Plumbum snapshot"
    )
    assert child_environment["CUSTOM_PROCESS_CONTROL"] == "preserved", (
        "Unrelated process controls must reach the package child"
    )
    assert child_environment["CUSTOM_LOCAL_CONTROL"] == "retained", (
        "Plumbum-only controls must reach the package child"
    )
    assert process_environment == process_before, "The nFPM PATH scope must unwind"
    assert local_double.env == local_before, "The Plumbum input scope must unwind"


def test_polythene_rootfs_handle_keeps_late_bound_exec_seam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rootfs handle resolves the current facade function after construction.

    Parameters
    ----------
    tmp_path : Path
        Provides a synthetic store and exported root path.
    monkeypatch : pytest.MonkeyPatch
        Replaces the module-level execution callback after handle construction.
    """
    handle = pkg_utils.PolytheneRootfs(
        command=("polythene",), uid="sample", store=tmp_path
    )
    assert handle.root == tmp_path / "sample", "Root must use the store and UID"
    observed: list[tuple[object, ...]] = []

    def replacement(*arguments: object) -> str:
        """Capture the replacement callback invocation and return its result."""
        observed.append(arguments)
        return "replacement"

    monkeypatch.setattr(pkg_utils, "polythene_exec", replacement)

    assert handle.exec("true") == "replacement", (
        "The handle must use the current facade execution callback"
    )
    assert observed == [(("polythene",), "sample", tmp_path.as_posix(), "true")], (
        "The callback must receive command, UID, store and child arguments"
    )


def test_polythene_facades_keep_rootfs_callbacks_isolated(tmp_path: Path) -> None:
    """Handles from separate facade instances keep their own command callback.

    Parameters
    ----------
    tmp_path : Path
        Temporary store shared by independent handles.
    """
    first = _Dependencies(
        command=lambda *_args: "first-command",
        execute=lambda *_args: "first-execute",
        run_tool_command=lambda _args: "first-tool",
        refresh_registry_image=lambda _image: None,
    )
    second = _Dependencies(
        command=lambda *_args: "second-command",
        execute=lambda *_args: "second-execute",
        run_tool_command=lambda _args: "second-tool",
        refresh_registry_image=lambda _image: None,
    )
    first_facade = make_polythene_facade(lambda: first)
    second_facade = make_polythene_facade(lambda: second)
    first_handle = first_facade.rootfs_type(
        command=("polythene",), uid="first", store=tmp_path
    )
    second_handle = second_facade.rootfs_type(
        command=("polythene",), uid="second", store=tmp_path
    )

    assert first_handle.exec("true") == "first-execute", (
        "The first handle must use the first facade's callback"
    )
    assert second_handle.exec("true") == "second-execute", (
        "The second handle must use the second facade's callback"
    )
