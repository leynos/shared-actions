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


class _ForbiddenAmbient:
    """Reject every attempted read of an ambient process environment."""

    def __iter__(self) -> typ.NoReturn:
        """Fail if the package boundary tries to merge ambient values."""
        message = "package_project must use its injected process environment"
        raise AssertionError(message)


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


def _assert_package_invocation(
    case: _PackageCase, calls: list[tuple[_Command, dict[str, str], Path]]
) -> None:
    """Check the recorded child invocation and environment precedence."""
    project = case.project
    source = project.project_dir
    frozen_inputs = case.frozen_inputs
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
    assert "CUSTOM_LOCAL_CONTROL" not in child_environment, (
        "Uncaptured Plumbum controls must not reach the package child"
    )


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

    def fake_package_child(
        _project: pkg_utils.PackagingProject,
        env: cabc.Mapping[str, str],
        _lookup: cabc.Callable[[str], str | None],
    ) -> str:
        """Record the explicit child environment and provide one package result."""
        assert local_double.directory == source, "Package child must use project cwd"
        command = _Command(("uv", "run", project.package_script.as_posix()))
        calls.append((command, dict(env), local_double.directory))
        dist = source / "dist"
        dist.mkdir(exist_ok=True)
        package = dist / "rust-toy-app_0.1.0-1_boundary.deb"
        package.write_bytes(b"package")
        return ""

    @contextlib.contextmanager
    def fake_ensure_nfpm(
        _project_dir: Path,
        _version: object,
        *,
        process_environment: dict[str, str],
        find_executable: cabc.Callable[[str], str | None],
    ) -> cabc.Iterator[Path]:
        """Expose nFPM's scoped process PATH to the child invocation."""
        assert find_executable("nfpm") is None, "The injected lookup must reach nFPM"
        with _nfpm_path_scope(process_environment, "nfpm-tools:process-path"):
            yield Path("nfpm")

    monkeypatch.setattr(pkg_utils, "local", local_double)
    monkeypatch.setattr(
        pkg_utils, "os", SimpleNamespace(environ=_ForbiddenAmbient()), raising=False
    )
    monkeypatch.setattr(pkg_utils, "_run_package_child", fake_package_child)
    monkeypatch.setattr(pkg_utils, "ensure_nfpm", fake_ensure_nfpm)
    process_before = process_environment.copy()
    local_before = local_environment.copy()

    packages = pkg_utils.package_project(
        project,
        build,
        environment=pkg_utils.PackagingEnvironment(
            process_environment,
            lambda _name: None,
        ),
        request=pkg_utils.PackagingRequest(config),
    )

    assert packages["deb"].read_bytes() == b"package", (
        "Package lookup must find the output created by the child"
    )
    _assert_package_invocation(case, calls)
    assert process_environment == process_before, "The nFPM PATH scope must unwind"
    assert local_double.env == local_before, "The Plumbum input scope must unwind"


def test_polythene_rootfs_handle_keeps_explicit_exec_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A constructed handle keeps its explicitly supplied execution dependency.

    Parameters
    ----------
    tmp_path : Path
        Synthetic store and exported root path.
    monkeypatch : pytest.MonkeyPatch
        Replaces an unrelated facade attribute to expose accidental global lookup.
    """
    observed: list[tuple[object, ...]] = []

    def run_tool(arguments: cabc.Sequence[str | Path]) -> str:
        """Record the explicit invocation and return its result."""
        observed.append(tuple(arguments))
        return "captured"

    facade = make_polythene_facade(
        _Dependencies(
            run_tool_command=run_tool,
            refresh_registry_image=lambda _image: None,
        )
    )
    handle = facade.rootfs_type(command=("polythene",), uid="sample", store=tmp_path)
    assert handle.root == tmp_path / "sample", "Root must use the store and UID"
    monkeypatch.setattr(pkg_utils, "polythene_exec", lambda *_args: "replacement")
    assert handle.exec("true") == "captured", (
        "The captured dependency must remain bound"
    )
    assert observed == [
        (
            "uv",
            "run",
            "polythene",
            "exec",
            "sample",
            "--store",
            tmp_path.as_posix(),
            "--",
            "true",
        )
    ], "The callback must receive command, UID, store and child arguments"


def test_polythene_facades_keep_rootfs_callbacks_isolated(tmp_path: Path) -> None:
    """Handles from separate facade instances keep their own command callback.

    Parameters
    ----------
    tmp_path : Path
        Temporary store shared by independent handles.
    """
    first = _Dependencies(
        run_tool_command=lambda _args: "first-tool",
        refresh_registry_image=lambda _image: None,
    )
    second = _Dependencies(
        run_tool_command=lambda _args: "second-tool",
        refresh_registry_image=lambda _image: None,
    )
    first_facade = make_polythene_facade(first)
    second_facade = make_polythene_facade(second)
    first_handle = first_facade.rootfs_type(
        command=("polythene",), uid="first", store=tmp_path
    )
    second_handle = second_facade.rootfs_type(
        command=("polythene",), uid="second", store=tmp_path
    )

    assert first_handle.exec("true") == "first-tool", (
        "The first handle must use the first facade's callback"
    )
    assert second_handle.exec("true") == "second-tool", (
        "The second handle must use the second facade's callback"
    )


def test_package_child_ignores_later_ambient_environment_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Changing uncaptured ambient state cannot change the package child controls.

    Parameters
    ----------
    tmp_path : Path
        Source and frozen build-output paths for two identical package requests.
    monkeypatch : pytest.MonkeyPatch
        Injects a child observer and optional tool/output boundaries.
    """
    case = _package_case(tmp_path)
    local_double = _Local({"AMBIENT_ONLY": "first"})
    children: list[dict[str, str]] = []

    def run_command(
        _project: pkg_utils.PackagingProject,
        env: cabc.Mapping[str, str],
        _lookup: cabc.Callable[[str], str | None],
    ) -> str:
        """Observe the effective environment without executing a package child."""
        children.append(dict(env))
        return ""

    @contextlib.contextmanager
    def available_nfpm(*_args: object, **_kwargs: object) -> cabc.Iterator[Path]:
        """Provide the optional tool without changing the environment."""
        yield Path("nfpm")

    monkeypatch.setattr(pkg_utils, "local", local_double)
    monkeypatch.setattr(pkg_utils, "_run_package_child", run_command)
    monkeypatch.setattr(pkg_utils, "ensure_nfpm", available_nfpm)
    monkeypatch.setattr(pkg_utils, "_packaged_outputs", lambda *_args: {})
    environment = pkg_utils.PackagingEnvironment(
        {"PATH": "captured-tools"},
        lambda _name: "nfpm",
    )
    for value in ("first", "second"):
        local_double.env["AMBIENT_ONLY"] = value
        pkg_utils.package_project(case.project, case.build, environment=environment)
    assert len(children) == 2, "Both package requests must reach the child boundary"
    assert children[0] == children[1], "Ambient changes must not affect child controls"
    assert "AMBIENT_ONLY" not in children[0], (
        "Only captured controls may reach the child"
    )
