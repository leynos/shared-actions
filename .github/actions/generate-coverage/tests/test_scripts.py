"""Tests for generate-coverage utility scripts.

This module exercises helper modules that are executed as separate script entry
points (`run_rust`, `run_python`, `install_cargo_nextest`) and validates their
interdependencies. It documents how script-level helpers are composed inside the
GitHub Action runtime for Rust and Python coverage flows.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import itertools
import os
import shlex
import shutil
import sys
import typing as typ
from pathlib import Path

import pytest
import yaml
from _coverage_test_support import _exit_code
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from lxml import etree
from plumbum import local
from script_loader import load_script_module

from cmd_utils_importer import import_cmd_utils
from test_support.cmd_mox_stub_adapter import Call, DefaultResponse
from test_support.plumbum_helpers import run_plumbum_command

if typ.TYPE_CHECKING:  # pragma: no cover - type hints only
    from types import ModuleType

    from syrupy.assertion import SnapshotAssertion

    from cmd_utils import RunResult
    from test_support.cmd_mox_stub_adapter import StubManager
else:
    RunResult = import_cmd_utils().RunResult


def run_script(script: Path, env: dict[str, str], *args: str) -> RunResult:
    """Run ``script`` with ``env`` and return the result.

    Parameters
    ----------
    script : Path
        Absolute path to the Python script to execute.
    env : dict[str, str]
        Environment variables to merge on top of the current environment.
    *args : str
        Additional positional arguments appended to the Python command.

    Returns
    -------
    RunResult
        A three-tuple of ``(return_code, stdout, stderr)``.

    Raises
    ------
    None
        This helper does not raise for non-zero exits; failures are conveyed
        via the returned exit code and stderr captured from the child process.
    """
    command = local[sys.executable][str(script)]
    if args:
        command = command[list(args)]
    root = Path(__file__).resolve().parents[4]
    merged = {**os.environ, **env}
    current_pp = merged.get("PYTHONPATH", "")
    merged["PYTHONPATH"] = (
        f"{root}{os.pathsep}{current_pp}" if current_pp else str(root)
    )
    merged["PYTHONIOENCODING"] = "utf-8"
    return run_plumbum_command(command, method="run", env=merged)


@pytest.fixture
def run_rust_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Return a freshly loaded ``run_rust`` module for testing."""
    return load_script_module(monkeypatch, "run_rust")


def _make_fake_cargo(
    stdout: str | typ.TextIO | None,
    stderr: str | typ.TextIO | None,
    *,
    returncode: int = 0,
    track_lifecycle: bool = False,
) -> object:
    """Return a fake ``cargo`` object yielding the given streams."""

    class FakeProc:
        """Minimal subprocess test double for cargo invocations."""

        def __init__(self) -> None:
            """Initialize the stub with the configured streams."""
            self.stdout = (
                stdout
                if hasattr(stdout, "readline")
                else None
                if stdout is None
                else io.StringIO(stdout)
            )
            self.stderr = (
                stderr
                if hasattr(stderr, "readline")
                else None
                if stderr is None
                else io.StringIO(stderr)
            )
            self.killed = False
            self.waited = False

        def poll(self) -> None:
            """Report that the process is still running."""

        def kill(self) -> None:
            """Record that the process was killed when lifecycle tracking is enabled."""
            if track_lifecycle:
                self.killed = True

        def wait(
            self,
            _timeout: float | None = None,
            **_kwargs: float | None,
        ) -> int:
            """Return the configured return code immediately."""
            if track_lifecycle:
                self.waited = True
            return returncode

    class FakeCargo:
        """Minimal cargo command stub with plumbum-like behaviour."""

        def __init__(self) -> None:
            """Initialize call-tracking state for the fake cargo command."""
            self.last_proc: FakeProc | None = None
            self.last_popen_kwargs: dict[str, object] | None = None
            self.bound_env: dict[str, str] | None = None

        def with_env(self, **env: str) -> FakeCargo:
            """Bind environment overrides and return the fake command."""
            self.bound_env = dict(env)
            return self

        def __getitem__(self, _args: list[str]) -> object:
            """Return a runner object for the given cargo arguments."""
            cargo = self

            class Runner:
                """Minimal runner object exposing ``popen``."""

                def popen(self, **_kw: object) -> FakeProc:
                    """Spawn and return the configured fake process."""
                    kwargs = dict(_kw)
                    if cargo.bound_env is not None:
                        kwargs["env"] = dict(cargo.bound_env)
                    cargo.last_popen_kwargs = kwargs
                    proc = FakeProc()
                    cargo.last_proc = proc
                    return proc

            return Runner()

    return FakeCargo()


class _WindowsPumpTimeoutFakeThread:
    """Thread stub that stays alive for a fixed number of joins."""

    def __init__(
        self,
        *,
        name: str,
        target: typ.Callable[..., object],
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> None:
        """Initialize the thread stub with ignored thread metadata."""
        _ = (name, target, args, kwargs)
        self.join_calls = 0

    def start(self) -> None:
        """Pretend to start the thread."""

    def is_alive(self) -> bool:
        """Report liveness until enough joins have occurred."""
        return self.join_calls < 2

    def join(self, timeout: float | None = None) -> None:
        """Record a join call without blocking."""
        _ = timeout
        self.join_calls += 1


class _WindowsPumpTimeoutFakeRunner:
    """Runner stub that returns the fake Windows process."""

    def __init__(self, proc: _WindowsPumpFakeProc) -> None:
        """Initialize the runner with the fake process to return."""
        self._proc = proc

    def popen(self, **_kw: object) -> _WindowsPumpFakeProc:
        """Return the pre-created fake process."""
        return self._proc


class _WindowsPumpTimeoutFakeCargoCommand:
    """Cargo command stub that yields the fake Windows runner."""

    def __init__(self, proc: _WindowsPumpFakeProc) -> None:
        """Initialize the cargo command with the fake process."""
        self._proc = proc

    def __getitem__(self, _args: list[str]) -> _WindowsPumpTimeoutFakeRunner:
        """Return a runner for the requested cargo arguments."""
        return _WindowsPumpTimeoutFakeRunner(self._proc)


@dataclasses.dataclass(frozen=True, slots=True)
class RustCoverageConfig:
    """Configuration for rust coverage test runs."""

    use_nextest: bool
    features: str = ""
    with_default_features: bool = True
    manifest_path: str = "Cargo.toml"
    extra_cargo_args: str = ""


@dataclasses.dataclass(frozen=True, slots=True)
class RustMainConfig:
    """Configuration for ``_run_rust_main_variant`` test helper."""

    use_nextest: bool
    manifest_path: Path = Path("Cargo.toml")


def _fake_libc(*, include_version: bool = True) -> object:
    """Create a libc stub for ``_is_musl`` unit tests."""

    class _FakeLibc:
        """Libc stub that exposes ``gnu_get_libc_version``."""

        def gnu_get_libc_version(self) -> str:
            """Return the GNU libc version ``2.31``, or an empty string if disabled."""
            return "2.31" if include_version else ""

    return lambda _library_name: _FakeLibc()


def _run_rust_coverage_test(
    tmp_path: Path,
    shell_stubs: StubManager,
    config: RustCoverageConfig,
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[str], Path, Path]:
    """Run ``run_rust.py`` with shared setup and return cargo argv + paths."""
    out = tmp_path / "cov.lcov"
    gh = tmp_path / "gh.txt"

    out.write_text("LF:200\nLH:163\n")
    shell_stubs.register(
        "cargo",
        default=DefaultResponse(stdout="Coverage: 81.5%\n"),
    )

    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "lcov",
        "INPUT_FEATURES": config.features,
        "INPUT_WITH_DEFAULT_FEATURES": (
            "true" if config.with_default_features else "false"
        ),
        "INPUT_USE_CARGO_NEXTEST": "true" if config.use_nextest else "false",
        "DETECTED_CARGO_MANIFEST": config.manifest_path,
        "INPUT_EXTRA_CARGO_ARGS": config.extra_cargo_args,
        "GITHUB_OUTPUT": str(gh),
    }

    monkeypatch.chdir(tmp_path)

    script = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"
    returncode, stdout, stderr = run_script(script, env)
    # Carry both streams into the failure message. Without them a non-zero exit
    # reports only the code, and the child's own diagnosis -- the traceback, the
    # shim's complaint, whatever run_rust.py printed -- is discarded exactly when
    # it is needed. The stderr assertion below is unreachable while the exit
    # assertion fails, so the detail has to travel in the message.
    assert returncode == 0, (
        f"run_rust.py exited {returncode}\n"
        f"--- stdout ---\n{stdout}\n"
        f"--- stderr ---\n{stderr}"
    )
    assert "Coverage" in stdout, f"expected a coverage report in stdout:\n{stdout}"

    calls = shell_stubs.calls_of("cargo")
    assert len(calls) == 1

    return calls[0].argv, out, gh


def _run_rust_coverage_call(
    tmp_path: Path,
    shell_stubs: StubManager,
    config: RustCoverageConfig,
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Call, Path, Path]:
    """Run ``run_rust.py`` and return the recorded cargo call + output paths."""
    _cargo_args, out, gh = _run_rust_coverage_test(
        tmp_path,
        shell_stubs,
        config,
        monkeypatch=monkeypatch,
    )
    calls = shell_stubs.calls_of("cargo")
    return calls[0], out, gh


#: What an expiry message must say. A cold build and a hang are
#: indistinguishable from outside cargo, so the message has to name the budget
#: and both ways to raise it, or the reader goes looking for a deadlock.
_EXPIRY_TERMS = ("cargo-wait-timeout", "RUN_RUST_CARGO_WAIT_TIMEOUT")


def _assert_watchdog_expiry(messages: list[tuple[str, bool]], *, budget: float) -> None:
    """Assert the watchdog reported one useful expiry for ``budget``."""
    expiry_positions = [
        index
        for index, (text, is_error) in enumerate(messages)
        if is_error and "cargo did not exit within" in text
    ]
    assert len(expiry_positions) == 1, f"expected one expiry, got {expiry_positions}"
    expiry_at = expiry_positions[0]
    expiry = messages[expiry_at][0]
    assert f"within {budget}s" in expiry, f"budget not named: {expiry!r}"
    for term in _EXPIRY_TERMS:
        assert term in expiry, f"{term} not named: {expiry!r}"
    # Before, not merely present: a budget reported after the kill tells an
    # operator nothing at the moment they need it.
    report = (f"cargo watchdog budget: {budget}s", False)
    assert report in messages[:expiry_at], (
        f"the budget was not reported before the expiry: {messages}"
    )


def test_run_rust_success(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path for ``run_rust.py``."""
    monkeypatch.setenv("CARGO_PROFILE_DEV_CODEGEN_BACKEND", "cranelift")
    monkeypatch.setenv("CARGO_PROFILE_TEST_CODEGEN_BACKEND", "cranelift")
    cargo_call, out, gh = _run_rust_coverage_call(
        tmp_path,
        shell_stubs,
        RustCoverageConfig(
            use_nextest=False,
            features="fast",
            with_default_features=False,
        ),
        monkeypatch=monkeypatch,
    )
    cargo_args = cargo_call.argv
    expected_args = [
        "llvm-cov",
        "--manifest-path",
        "Cargo.toml",
        "--workspace",
        "--no-default-features",
        "--features",
        "fast",
        "--lcov",
        "--output-path",
        str(out),
    ]
    assert cargo_args == expected_args
    assert "CARGO_PROFILE_DEV_CODEGEN_BACKEND" not in cargo_call.env
    assert "CARGO_PROFILE_TEST_CODEGEN_BACKEND" not in cargo_call.env

    data = gh.read_text().splitlines()
    assert f"file={out}" in data
    assert "percent=81.50" in data


def test_run_rust_appends_extra_cargo_args(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Caller-supplied Cargo arguments precede the report output arguments."""
    cargo_args, out, _gh = _run_rust_coverage_test(
        tmp_path,
        shell_stubs,
        RustCoverageConfig(
            use_nextest=False,
            extra_cargo_args="--exclude rustc-proxy --exclude coverage-helper",
        ),
        monkeypatch=monkeypatch,
    )
    assert cargo_args == [
        "llvm-cov",
        "--manifest-path",
        "Cargo.toml",
        "--workspace",
        "--exclude",
        "rustc-proxy",
        "--exclude",
        "coverage-helper",
        "--lcov",
        "--output-path",
        str(out),
    ]


def test_run_rust_nextest_command(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``run_rust.py`` uses cargo llvm-cov nextest when enabled."""
    cargo_args, out, _gh = _run_rust_coverage_test(
        tmp_path,
        shell_stubs,
        RustCoverageConfig(use_nextest=True),
        monkeypatch=monkeypatch,
    )
    expected_args = [
        "llvm-cov",
        "nextest",
        "--manifest-path",
        "Cargo.toml",
        "--workspace",
        "--lcov",
        "--output-path",
        str(out),
    ]
    assert cargo_args == expected_args
    assert not (tmp_path / ".config" / "nextest.toml").exists()


def test_run_rust_uses_detected_manifest_path(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detected manifest path is propagated to cargo llvm-cov."""
    cargo_args, _out, _gh = _run_rust_coverage_test(
        tmp_path,
        shell_stubs,
        RustCoverageConfig(use_nextest=False, manifest_path="rust-toy-app/Cargo.toml"),
        monkeypatch=monkeypatch,
    )
    assert "llvm-cov" in cargo_args
    mp_idx = cargo_args.index("--manifest-path")
    assert cargo_args[mp_idx + 1] == "rust-toy-app/Cargo.toml"
    assert "nextest" not in cargo_args


def test_run_rust_omitted_manifest_arg_ignores_blank_detected_manifest(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Omitted manifest CLI arg falls back to Cargo.toml for blank env values."""
    cargo_args, _out, _gh = _run_rust_coverage_test(
        tmp_path,
        shell_stubs,
        RustCoverageConfig(use_nextest=False, manifest_path=" \t "),
        monkeypatch=monkeypatch,
    )
    mp_idx = cargo_args.index("--manifest-path")
    assert cargo_args[mp_idx + 1] == "Cargo.toml"


@pytest.mark.parametrize(
    "case",
    [
        (
            True,
            "fast",
            False,
            "Cargo.toml",
            [
                "llvm-cov",
                "nextest",
                "--manifest-path",
                "Cargo.toml",
                "--workspace",
                "--no-default-features",
                "--features",
                "fast",
                "--lcov",
                "--output-path",
            ],
        ),
        (
            False,
            "",
            True,
            "rust-toy-app/Cargo.toml",
            [
                "llvm-cov",
                "--manifest-path",
                "rust-toy-app/Cargo.toml",
                "--workspace",
                "--lcov",
                "--output-path",
            ],
        ),
    ],
)
def test_get_cargo_coverage_cmd_variants(
    run_rust_module: ModuleType,
    case: tuple[bool, str, bool, str, list[str]],
) -> None:
    """``get_cargo_coverage_cmd`` varies arguments based on nextest usage."""
    use_nextest, features, with_default, manifest_path, expected = case
    out = Path("cov.lcov")
    args = run_rust_module.get_cargo_coverage_cmd(
        "lcov",
        out,
        features,
        manifest_path=Path(manifest_path),
        with_default=with_default,
        use_nextest=use_nextest,
    )
    assert args == [*expected, str(out)]


@pytest.mark.parametrize(
    ("output_format", "out_name", "expect_summary_only"),
    [
        ("text", "cov.txt", True),
        ("cobertura", "cov.xml", False),
    ],
)
def test_get_cargo_coverage_cmd_summary_only_by_format(
    run_rust_module: ModuleType,
    output_format: str,
    out_name: str,
    *,
    expect_summary_only: bool,
) -> None:
    """File formats omit ``--summary-only``; streamed formats keep it."""
    args = run_rust_module.get_cargo_coverage_cmd(
        output_format,
        Path(out_name),
        "",
        manifest_path=Path("Cargo.toml"),
        with_default=True,
        use_nextest=False,
    )
    assert ("--summary-only" in args) is expect_summary_only


def test_get_cargo_coverage_cmd_inserts_extra_args_before_report_tail(
    run_rust_module: ModuleType,
) -> None:
    """Extra Cargo arguments are inserted after workspace selection."""
    baseline = run_rust_module.get_cargo_coverage_cmd(
        "lcov",
        Path("cov.lcov"),
        "",
        manifest_path=Path("Cargo.toml"),
        with_default=True,
        use_nextest=False,
    )
    with_extra = run_rust_module.get_cargo_coverage_cmd(
        "lcov",
        Path("cov.lcov"),
        "",
        manifest_path=Path("Cargo.toml"),
        with_default=True,
        use_nextest=False,
        extra_cargo_args=["--exclude", "rustc-proxy"],
    )
    assert baseline == [
        "llvm-cov",
        "--manifest-path",
        "Cargo.toml",
        "--workspace",
        "--lcov",
        "--output-path",
        "cov.lcov",
    ]
    assert with_extra == [
        *baseline[:-3],
        "--exclude",
        "rustc-proxy",
        *baseline[-3:],
    ]


@pytest.mark.parametrize(
    "package_args",
    [
        ["--package", "coverage-helper"],
        ["-p", "coverage-helper"],
        ["-pcoverage-helper"],
        ["--package=coverage-helper"],
    ],
)
def test_get_cargo_coverage_cmd_drops_workspace_for_package_selection(
    run_rust_module: ModuleType,
    package_args: list[str],
) -> None:
    """Explicit package selection replaces the all-workspace default."""
    args = run_rust_module.get_cargo_coverage_cmd(
        "lcov",
        Path("cov.lcov"),
        "",
        manifest_path=Path("Cargo.toml"),
        with_default=True,
        use_nextest=False,
        extra_cargo_args=package_args,
    )
    assert "--workspace" not in args
    assert args[3 : 3 + len(package_args)] == package_args


def test_get_cargo_coverage_cmd_keeps_workspace_for_exclusions(
    run_rust_module: ModuleType,
) -> None:
    """Cargo exclusions retain the workspace selector they refine."""
    args = run_rust_module.get_cargo_coverage_cmd(
        "lcov",
        Path("cov.lcov"),
        "",
        manifest_path=Path("Cargo.toml"),
        with_default=True,
        use_nextest=False,
        extra_cargo_args=["--exclude", "rustc-proxy"],
    )
    assert args[3:6] == ["--workspace", "--exclude", "rustc-proxy"]


_EXTRA_CARGO_ARGS_SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
_CARGO_ARG_TOKEN = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_=./ ",
    min_size=1,
    max_size=24,
)


@_EXTRA_CARGO_ARGS_SETTINGS
@given(tokens=st.lists(_CARGO_ARG_TOKEN, max_size=8))
def test_parse_extra_cargo_args_round_trips_shell_quoted_tokens(
    run_rust_module: ModuleType,
    tokens: list[str],
) -> None:
    """Shell-quoted argument sequences retain every token and its order."""
    assert run_rust_module._parse_extra_cargo_args(shlex.join(tokens)) == tokens


@_EXTRA_CARGO_ARGS_SETTINGS
@given(values=st.lists(_CARGO_ARG_TOKEN, max_size=8))
def test_extra_cargo_args_retain_order_in_primary_command(
    run_rust_module: ModuleType,
    values: list[str],
) -> None:
    """Every parsed token reaches the primary Cargo command in order."""
    tokens = [f"--config={value}" for value in values]
    parsed = run_rust_module._parse_extra_cargo_args(shlex.join(tokens))
    args = run_rust_module.get_cargo_coverage_cmd(
        "lcov",
        Path("cov.lcov"),
        "",
        manifest_path=Path("Cargo.toml"),
        with_default=True,
        use_nextest=False,
        extra_cargo_args=parsed,
    )
    workspace_index = args.index("--workspace")
    format_index = args.index("--lcov")
    assert args[workspace_index + 1 : format_index] == tokens


@_EXTRA_CARGO_ARGS_SETTINGS
@given(fragment=st.text(alphabet="abcdefghijklmnopqrstuvwxyz -_", max_size=40))
def test_parse_extra_cargo_args_rejects_unterminated_quotes(
    run_rust_module: ModuleType,
    fragment: str,
) -> None:
    """Every unmatched double quote is rejected with the canonical diagnostic."""
    with pytest.raises(ValueError, match="Invalid extra-cargo-args value"):
        run_rust_module._parse_extra_cargo_args(f'--package "{fragment}')


def test_parse_extra_cargo_args_rejects_malformed_quoting(
    run_rust_module: ModuleType,
) -> None:
    """Malformed shell quoting is reported as an input validation error."""
    with pytest.raises(ValueError, match="Invalid extra-cargo-args value"):
        run_rust_module._parse_extra_cargo_args('--exclude "unterminated')


def test_main_translates_invalid_extra_cargo_args_into_typer_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_rust_module: ModuleType,
) -> None:
    """``main`` converts malformed Cargo arguments into a clean exit code 2."""
    output = tmp_path / "cov.lcov"
    github_output = tmp_path / "gh.txt"

    def fail_if_cargo_runs(*_args: object, **_kwargs: object) -> None:
        pytest.fail("cargo must not run when argument validation fails")

    monkeypatch.setattr(run_rust_module, "_run_cargo", fail_if_cargo_runs)
    with pytest.raises(run_rust_module.typer.Exit) as excinfo:
        run_rust_module.main(
            output,
            "",
            with_default=True,
            use_nextest=False,
            lang="rust",
            fmt="lcov",
            manifest_path=Path("Cargo.toml"),
            github_output=github_output,
            extra_cargo_args='--exclude "unterminated',
            with_cucumber_rs=False,
        )
    assert _exit_code(excinfo.value) == 2
    assert "Invalid extra-cargo-args value" in capsys.readouterr().err


@dataclasses.dataclass(frozen=True, slots=True)
class ExtraCargoArgsPrecedenceCase:
    """CLI value and the Cargo arguments it should produce."""

    cli_value: str | None
    expected: tuple[str, ...]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            ExtraCargoArgsPrecedenceCase(cli_value="", expected=()),
            id="explicit-empty-suppresses-env",
        ),
        pytest.param(
            ExtraCargoArgsPrecedenceCase(
                cli_value="--package cli-crate", expected=("--package", "cli-crate")
            ),
            id="explicit-value-wins",
        ),
        pytest.param(
            ExtraCargoArgsPrecedenceCase(
                cli_value=None, expected=("--exclude", "env-crate")
            ),
            id="omitted-uses-env",
        ),
    ],
)
def test_main_extra_cargo_args_cli_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    case: ExtraCargoArgsPrecedenceCase,
) -> None:
    """An explicit CLI value, including an empty one, overrides the environment."""
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "cov.lcov"
    output.write_text("LF:10\nLH:10\n")
    github_output = tmp_path / "gh.txt"
    monkeypatch.setenv("INPUT_EXTRA_CARGO_ARGS", "--exclude env-crate")
    recorded: dict[str, object] = {}

    def fake_run_cargo(args: list[str], **_kwargs: object) -> str:
        recorded["args"] = args
        return "Coverage: 100%"

    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)
    run_rust_module.main(
        output,
        "",
        with_default=True,
        use_nextest=False,
        lang="rust",
        fmt="lcov",
        manifest_path=Path("Cargo.toml"),
        github_output=github_output,
        extra_cargo_args=case.cli_value,
        with_cucumber_rs=False,
        baseline_file=None,
    )

    args = typ.cast("list[str]", recorded["args"])
    extra = list(case.expected)
    selects_package = "--package" in extra
    # Compare the whole command: a slice around the extra arguments would be
    # vacuous for the empty case and would not detect a leaked environment
    # value elsewhere in the argument list.
    assert args == [
        "llvm-cov",
        "--manifest-path",
        "Cargo.toml",
        *([] if selects_package else ["--workspace"]),
        *extra,
        "--lcov",
        "--output-path",
        str(output),
    ]
    # Package selection must still suppress the default workspace selector.
    assert ("--workspace" in args) is not selects_package


def test_parse_extra_cargo_args_or_exit_translates_value_error(
    capsys: pytest.CaptureFixture[str],
    run_rust_module: ModuleType,
) -> None:
    """The CLI parser boundary emits stderr and exits with status 2."""
    with pytest.raises(run_rust_module.typer.Exit) as excinfo:
        run_rust_module._parse_extra_cargo_args_or_exit('--exclude "unterminated')
    assert _exit_code(excinfo.value) == 2
    assert "Invalid extra-cargo-args value" in capsys.readouterr().err


def _run_rust_main_variant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    config: RustMainConfig,
) -> tuple[list[str], Path, Path]:
    """Run ``main`` with the provided nextest flag and return captured data."""
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "cov.lcov"
    output.write_text("LF:10\nLH:10\n")
    github_output = tmp_path / "gh.txt"
    recorded: dict[str, object] = {}

    def fake_run_cargo(
        args: list[str],
        *,
        env_overrides: typ.Mapping[str, str] | None = None,
        env_unsets: typ.Iterable[str] = (),
    ) -> str:
        """Record the cargo arguments and environment, then return 100% coverage."""
        recorded["args"] = args
        recorded["env_overrides"] = dict(env_overrides or {})
        recorded["env_unsets"] = tuple(env_unsets)
        return "Coverage: 100%"

    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)

    run_rust_module.main(
        output,
        "",
        with_default=True,
        use_nextest=config.use_nextest,
        lang="rust",
        fmt="lcov",
        manifest_path=config.manifest_path,
        github_output=github_output,
        cucumber_rs_features="",
        cucumber_rs_args="",
        with_cucumber_rs=False,
        baseline_file=None,
    )
    return typ.cast("list[str]", recorded["args"]), github_output, output


@pytest.mark.parametrize("use_nextest", [True, False])
def test_run_rust_main_nextest_variants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    *,
    use_nextest: bool,
) -> None:
    """``main`` toggles nextest usage based on configuration."""
    args, github_output, output = _run_rust_main_variant(
        tmp_path,
        monkeypatch,
        run_rust_module,
        RustMainConfig(use_nextest=use_nextest),
    )

    if use_nextest:
        assert args[:2] == ["llvm-cov", "nextest"]
        assert "--manifest-path" in args
        assert "Cargo.toml" in args
        data = github_output.read_text().splitlines()
        assert f"file={output}" in data
        assert "percent=100.00" in data
    else:
        assert "llvm-cov" in args
        assert "nextest" not in args
        assert "--manifest-path" in args
        assert "Cargo.toml" in args


def test_run_rust_cranelift_project_uses_llvm_codegen_env(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coverage exports LLVM env overrides for Cranelift-configured repos.

    When a Rust project uses the Cranelift codegen backend (configured in
    .cargo/config.toml), the coverage action must still invoke cargo with
    environment overrides that force nested cargo invocations spawned by
    cargo-llvm-cov back onto LLVM, because source-based code coverage
    (-C instrument-coverage) is an LLVM-only feature.

    In a real-world scenario, the Cranelift component would be installed via
    ``rustup component add rustc-codegen-cranelift-preview``.
    """
    # Simulate a Cranelift-configured project
    cargo_config_dir = tmp_path / ".cargo"
    cargo_config_dir.mkdir()
    (cargo_config_dir / "config.toml").write_text(
        "[unstable]\ncodegen-backend = true\n\n"
        '[profile.dev]\ncodegen-backend = "cranelift"\n\n'
        '[profile.test]\ncodegen-backend = "cranelift"\n',
    )

    cargo_call, _out, _gh = _run_rust_coverage_call(
        tmp_path,
        shell_stubs,
        RustCoverageConfig(use_nextest=True),
        monkeypatch=monkeypatch,
    )

    assert cargo_call.argv[:2] == ["llvm-cov", "nextest"]
    assert "--config" not in cargo_call.argv
    assert cargo_call.env["CARGO_PROFILE_DEV_CODEGEN_BACKEND"] == "llvm"
    assert cargo_call.env["CARGO_PROFILE_TEST_CODEGEN_BACKEND"] == "llvm"


def test_get_cargo_coverage_env_cranelift_variants(
    tmp_path: Path, run_rust_module: ModuleType
) -> None:
    """Config or manifest Cranelift settings get overrides; LLVM repos do not."""
    cargo_config_dir = tmp_path / ".cargo"
    cargo_config_dir.mkdir()
    cargo_config = cargo_config_dir / "config.toml"
    manifest_path = tmp_path / "Cargo.toml"
    manifest_path.write_text("[package]\nname = 'demo'\nversion = '0.1.0'\n")

    cargo_config.write_text(
        "[profile.dev]\ncodegen-backend = 'cranelift'\n",
        encoding="utf-8",
    )
    assert run_rust_module.get_cargo_coverage_env(manifest_path) == {
        "CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm",
        "CARGO_PROFILE_TEST_CODEGEN_BACKEND": "llvm",
    }

    cargo_config.write_text(
        "[profile.dev]\ncodegen-backend = 'llvm'\n", encoding="utf-8"
    )
    manifest_path.write_text(
        "[package]\nname = 'demo'\nversion = '0.1.0'\n\n"
        '[profile.dev]\ncodegen-backend = "cranelift"\n',
        encoding="utf-8",
    )
    assert run_rust_module.get_cargo_coverage_env(manifest_path) == {
        "CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm",
        "CARGO_PROFILE_TEST_CODEGEN_BACKEND": "llvm",
    }

    manifest_path.write_text(
        "[package]\nname = 'demo'\nversion = '0.1.0'\n\n"
        "[profile.test]\ncodegen-backend = 'cranelift'\n",
        encoding="utf-8",
    )
    assert run_rust_module.get_cargo_coverage_env(manifest_path) == {
        "CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm",
        "CARGO_PROFILE_TEST_CODEGEN_BACKEND": "llvm",
    }

    manifest_path.write_text(
        "[package]\nname = 'demo'\nversion = '0.1.0'\n\n"
        "[profile.dev] # comment\ncodegen-backend = 'cranelift'\n",
        encoding="utf-8",
    )
    assert run_rust_module.get_cargo_coverage_env(manifest_path) == {
        "CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm",
        "CARGO_PROFILE_TEST_CODEGEN_BACKEND": "llvm",
    }

    manifest_path.write_text(
        "[package]\nname = 'demo'\nversion = '0.1.0'\n\n"
        "[profile.dev]\ncodegen-backend = 'llvm'\n",
        encoding="utf-8",
    )
    assert run_rust_module.get_cargo_coverage_env(manifest_path) == {}


def test_get_cargo_coverage_env_workspace_member_manifest_cranelift(
    tmp_path: Path, run_rust_module: ModuleType
) -> None:
    """Workspace-root profile-only Cranelift is not detected for members."""
    workspace_manifest = tmp_path / "Cargo.toml"
    workspace_manifest.write_text(
        '[workspace]\nmembers = ["crates/foo"]\n\n'
        "[profile.dev]\ncodegen-backend = 'cranelift'\n",
        encoding="utf-8",
    )
    member_dir = tmp_path / "crates" / "foo"
    member_dir.mkdir(parents=True)
    member_manifest = member_dir / "Cargo.toml"
    member_manifest.write_text(
        '[package]\nname = "foo"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )

    # This is a documented limitation for now: manifest scanning only inspects
    # the selected member manifest, not workspace-root profile sections.
    assert run_rust_module.get_cargo_coverage_env(member_manifest) == {}


def test_nextest_config_is_temporary(
    tmp_path: Path, run_rust_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Temporary nextest config is created and cleaned up when missing."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NEXTEST_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    config_path = tmp_path / ".config" / "nextest.toml"
    assert not config_path.exists()

    with run_rust_module.ensure_nextest_config() as path:
        assert path.resolve() == config_path
        assert path.exists()
        assert (
            path.read_text(encoding="utf-8") == run_rust_module.NEXTEST_DEFAULT_CONFIG
        )

    assert not config_path.exists()
    assert not config_path.parent.exists()


def test_nextest_config_preserves_existing(
    tmp_path: Path, run_rust_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing nextest config stays untouched."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NEXTEST_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    config_path = tmp_path / ".config" / "nextest.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("[profile.default]\n", encoding="utf-8")

    with run_rust_module.ensure_nextest_config() as path:
        assert path.resolve() == config_path
        assert path.read_text(encoding="utf-8") == "[profile.default]\n"

    assert config_path.exists()
    assert config_path.read_text(encoding="utf-8") == "[profile.default]\n"


def test_nextest_config_respects_env_path(
    tmp_path: Path, run_rust_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NEXTEST_CONFIG is respected when provided."""
    config_path = tmp_path / "custom" / "nextest.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("[profile.default]\n", encoding="utf-8")
    monkeypatch.setenv("NEXTEST_CONFIG", str(config_path))

    with run_rust_module.ensure_nextest_config() as path:
        assert path.resolve() == config_path
        assert path.read_text(encoding="utf-8") == "[profile.default]\n"

    assert config_path.exists()


def test_nextest_config_prefers_xdg_when_present(
    tmp_path: Path, run_rust_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """XDG config is preferred when it exists and no env override is set."""
    xdg_home = tmp_path / "xdg"
    config_path = xdg_home / "nextest" / "config.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("[profile.default]\n", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_home))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NEXTEST_CONFIG", raising=False)

    with run_rust_module.ensure_nextest_config() as path:
        assert path.resolve() == config_path
        assert path.read_text(encoding="utf-8") == "[profile.default]\n"

    assert config_path.exists()


def test_run_cargo_windows(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``_run_cargo`` streams output correctly on Windows."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")

    def fake_echo(line: str, *, err: bool = False, nl: bool = True) -> None:
        """Print ``line`` to stderr or stdout, with the newline set by ``nl``."""
        print(line, end="\n" if nl else "", file=sys.stderr if err else sys.stdout)

    monkeypatch.setattr(mod.typer, "echo", fake_echo)

    monkeypatch.setattr(mod, "cargo", _make_fake_cargo("out-line\r\n", "err-line\n"))
    res = mod._run_cargo([])
    captured = capsys.readouterr()
    assert "out-line\r\n" in captured.out
    assert "err-line\n" in captured.err
    assert res == "out-line"


def test_run_cargo_windows_closes_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` closes captured streams on success."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_args, **_kwargs: None)

    class TrackingStream(io.StringIO):
        """String stream that counts close calls."""

        def __init__(self, value: str) -> None:
            """Initialize the stream with the provided text."""
            super().__init__(value)
            self.close_calls = 0

        def close(self) -> None:
            """Close the stream and record the close call."""
            self.close_calls += 1
            super().close()

    stdout = TrackingStream("out-line\n")
    stderr = TrackingStream("err-line\n")
    fake_cargo = _make_fake_cargo(stdout, stderr)
    monkeypatch.setattr(mod, "cargo", fake_cargo)

    result = mod._run_cargo(["llvm-cov"])

    assert result == "out-line"
    assert stdout.closed
    assert stderr.closed
    assert stdout.close_calls >= 1
    assert stderr.close_calls >= 1


def test_run_cargo_passes_env_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` merges env overrides into the spawned cargo process."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_a, **_k: None)
    monkeypatch.setenv("RUN_RUST_INHERITED", "present")
    monkeypatch.setenv("CARGO_PROFILE_DEV_CODEGEN_BACKEND", "cranelift")

    fake_cargo = _make_fake_cargo("out-line\n", "err-line\n")
    monkeypatch.setattr(mod, "cargo", fake_cargo)

    result = mod._run_cargo(
        ["llvm-cov"],
        env_unsets=("CARGO_PROFILE_DEV_CODEGEN_BACKEND",),
        env_overrides={"CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm"},
    )

    assert result == "out-line"
    assert fake_cargo.last_popen_kwargs is not None
    env = typ.cast("dict[str, str]", fake_cargo.last_popen_kwargs["env"])
    assert env["RUN_RUST_INHERITED"] == "present"
    assert env["CARGO_PROFILE_DEV_CODEGEN_BACKEND"] == "llvm"


def test_run_cargo_unix_pump_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` aborts when the pump loop outlives the wait timeout."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "posix")
    messages: list[tuple[str, bool]] = []

    def fake_echo(message: str, *, err: bool = False, nl: bool = True) -> None:
        """Record ``message`` and whether it went to stderr, ignoring ``nl``."""
        _ = nl
        messages.append((message, err))

    monkeypatch.setattr(mod.typer, "echo", fake_echo)
    monkeypatch.setenv("RUN_RUST_CARGO_WAIT_TIMEOUT", "1")

    class FakeSelector:
        """Selector stub that never yields readable events."""

        def __init__(self) -> None:
            """Initialize the selector with a non-empty registration map."""
            self._map = {"stdout": object()}

        def register(self, fileobj: object, event: object, data: str) -> None:
            """Accept a selector registration without storing it."""
            _ = (fileobj, event, data)

        def get_map(self) -> dict[str, object]:
            """Return the current selector registration map."""
            return self._map

        def select(self, timeout: float | None = None) -> list[tuple[object, object]]:
            """Return no ready events for the given timeout."""
            _ = timeout
            return []

        def close(self) -> None:
            """Close the selector stub."""

    class FakeProc:
        """Minimal subprocess test double for timeout handling."""

        def __init__(self) -> None:
            """Initialize the stub with empty captured streams."""
            self.stdout = io.StringIO("")
            self.stderr = io.StringIO("")
            self.killed = False
            self.waited = False

        def poll(self) -> None:
            """Report that the process is still running."""

        def kill(self) -> None:
            """Record that the process was killed."""
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            """Record the wait and return success."""
            _ = timeout
            self.waited = True
            return 0

    fake_proc = FakeProc()

    class FakeRunner:
        """Runner stub that always returns the fake process."""

        def popen(self, **_kw: object) -> FakeProc:
            """Return the pre-created fake process."""
            return fake_proc

    class FakeCargoCommand:
        """Cargo command stub that returns the fake runner."""

        def __getitem__(self, _args: list[str]) -> FakeRunner:
            """Return a runner for the requested cargo arguments."""
            return FakeRunner()

    monkeypatch.setattr(mod, "cargo", FakeCargoCommand())
    monkeypatch.setattr(mod.selectors, "DefaultSelector", FakeSelector)
    time_values = iter([0.0, 0.0, 0.5, 1.0])
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(time_values))

    with pytest.raises(mod.typer.Exit) as excinfo:
        mod._run_cargo(["llvm-cov"])

    assert _exit_code(excinfo.value) == 1
    assert fake_proc.killed
    assert fake_proc.waited
    _assert_watchdog_expiry(messages, budget=1.0)


def test_run_cargo_invalid_timeout_does_not_spawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid wait-timeout values fail before cargo is spawned."""
    mod = load_script_module(monkeypatch, "run_rust")
    messages: list[tuple[str, bool]] = []

    def fake_echo(message: str, *, err: bool = False, nl: bool = True) -> None:
        """Record ``message`` and whether it went to stderr, ignoring ``nl``."""
        _ = nl
        messages.append((message, err))

    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", fake_echo)
    monkeypatch.setenv("RUN_RUST_CARGO_WAIT_TIMEOUT", "not-a-float")

    fake_cargo = _make_fake_cargo("out-line\n", "err-line\n")
    monkeypatch.setattr(mod, "cargo", fake_cargo)

    with pytest.raises(mod.typer.Exit) as excinfo:
        mod._run_cargo(["llvm-cov"])

    assert _exit_code(excinfo.value) == 1
    assert fake_cargo.last_proc is None
    assert (
        "::error::RUN_RUST_CARGO_WAIT_TIMEOUT must be a number; got 'not-a-float'",
        True,
    ) in messages


def _make_cucumber_spy(
    calls: list[dict[str, object]],
) -> typ.Callable[..., None]:
    """Return a ``run_cucumber_rs_coverage`` spy that records its call arguments."""

    def _spy(
        out: Path,
        fmt: str,
        features: str,
        *,
        manifest_path: Path,
        cargo_env: typ.Mapping[str, str],
        with_default: bool,
        use_nextest: bool,
        cucumber_rs_features: str,
        cucumber_rs_args: str,
        all_features: bool = False,
        all_targets: bool = False,
        allow_no_tests: bool = False,
        extra_cargo_args: typ.Sequence[str] = (),
    ) -> None:
        """Append the arguments of one cucumber coverage call to ``calls``.

        ``allow_no_tests`` is accepted but not recorded.
        """
        calls.append(
            {
                "out": out,
                "fmt": fmt,
                "features": features,
                "manifest_path": manifest_path,
                "cargo_env": cargo_env,
                "with_default": with_default,
                "use_nextest": use_nextest,
                "cucumber_rs_features": cucumber_rs_features,
                "cucumber_rs_args": cucumber_rs_args,
                "all_features": all_features,
                "all_targets": all_targets,
                "extra_cargo_args": list(extra_cargo_args),
            }
        )

    return _spy


def test_main_reuses_cargo_env_for_cucumber(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
) -> None:
    """``main`` computes cargo env once and threads it into cucumber coverage."""
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "cov.lcov"
    output.write_text("LF:10\nLH:10\n", encoding="utf-8")
    github_output = tmp_path / "gh.txt"
    cargo_env = {"CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm"}
    env_calls: list[Path] = []
    run_cargo_env_calls: list[typ.Mapping[str, str] | None] = []
    cucumber_calls: list[dict[str, object]] = []

    def fake_get_cargo_coverage_env(manifest_path: Path) -> dict[str, str]:
        """Record the manifest path and return the canned cargo environment."""
        env_calls.append(manifest_path)
        return cargo_env

    def fake_run_cargo(
        args: list[str],
        *,
        env_overrides: typ.Mapping[str, str] | None = None,
        env_unsets: typ.Iterable[str] = (),
    ) -> str:
        """Record the environment overrides and return 100% coverage.

        The arguments and environment unsets are ignored.
        """
        _ = (args, env_unsets)
        run_cargo_env_calls.append(env_overrides)
        return "Coverage: 100%"

    cucumber_spy = _make_cucumber_spy(cucumber_calls)

    monkeypatch.setattr(
        run_rust_module, "get_cargo_coverage_env", fake_get_cargo_coverage_env
    )
    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)
    monkeypatch.setattr(run_rust_module, "run_cucumber_rs_coverage", cucumber_spy)

    manifest_path = Path("rust-toy-app/Cargo.toml")
    run_rust_module.main(
        output,
        "",
        with_default=True,
        use_nextest=False,
        lang="rust",
        fmt="lcov",
        manifest_path=manifest_path,
        github_output=github_output,
        cucumber_rs_features="tests/features",
        cucumber_rs_args="--tag fast",
        extra_cargo_args="--exclude rustc-proxy",
        with_cucumber_rs=True,
        baseline_file=None,
    )

    assert env_calls == [manifest_path]
    assert run_cargo_env_calls == [cargo_env]
    assert run_cargo_env_calls[0] is cargo_env
    assert len(cucumber_calls) == 1
    assert cucumber_calls[0]["cargo_env"] is cargo_env
    assert cucumber_calls[0]["extra_cargo_args"] == ["--exclude", "rustc-proxy"]


@_EXTRA_CARGO_ARGS_SETTINGS
@given(values=st.lists(_CARGO_ARG_TOKEN, max_size=8))
def test_extra_cargo_args_retain_order_in_cucumber_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    values: list[str],
) -> None:
    """Every parsed token reaches the cucumber Cargo command in order."""
    tokens = [f"--config={value}" for value in values]
    out = tmp_path / "cov.lcov"
    cucumber_file = tmp_path / "cov.cucumber.lcov"
    out.write_text("TN:primary\nend_of_record\n", encoding="utf-8")
    cucumber_file.write_text("TN:cucumber\nend_of_record\n", encoding="utf-8")
    cargo_calls: list[list[str]] = []

    def fake_run_cargo(
        args: list[str],
        *,
        env_overrides: typ.Mapping[str, str] | None = None,
        env_unsets: typ.Iterable[str] = (),
    ) -> str:
        _ = (env_overrides, env_unsets)
        cargo_calls.append(args)
        return "Coverage: 100%"

    monkeypatch.setattr(run_rust_module, "_run_cargo", fake_run_cargo)
    run_rust_module.run_cucumber_rs_coverage(
        out,
        "lcov",
        "",
        manifest_path=Path("Cargo.toml"),
        cargo_env={},
        with_default=True,
        use_nextest=False,
        cucumber_rs_features="tests/features",
        cucumber_rs_args="",
        extra_cargo_args=tokens,
    )
    assert len(cargo_calls) == 1
    args = cargo_calls[0]
    workspace_index = args.index("--workspace")
    format_index = args.index("--lcov")
    assert args[workspace_index + 1 : format_index] == tokens


@dataclasses.dataclass(frozen=True, slots=True)
class OptionalCucumberCoverageCase:
    """Inputs and expectation for optional cucumber coverage gating."""

    enabled: bool
    features_path: str
    expected_calls: int


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            OptionalCucumberCoverageCase(
                enabled=False, features_path="tests/features", expected_calls=0
            ),
            id="disabled",
        ),
        pytest.param(
            OptionalCucumberCoverageCase(
                enabled=True, features_path="", expected_calls=0
            ),
            id="missing-features",
        ),
        pytest.param(
            OptionalCucumberCoverageCase(
                enabled=True, features_path="tests/features", expected_calls=1
            ),
            id="enabled-with-features",
        ),
    ],
)
def test_run_optional_cucumber_coverage_requires_both_inputs(
    monkeypatch: pytest.MonkeyPatch,
    run_rust_module: ModuleType,
    case: OptionalCucumberCoverageCase,
) -> None:
    """Optional cucumber coverage runs only when enabled and configured."""
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        run_rust_module, "run_cucumber_rs_coverage", _make_cucumber_spy(calls)
    )
    targets = run_rust_module.CoverageTargets(
        out=Path("cov.lcov"),
        lang="rust",
        fmt="lcov",
        manifest_path=Path("Cargo.toml"),
        github_output=Path("gh.txt"),
        baseline_file=None,
    )
    selection = run_rust_module.FeatureSelection(
        features="",
        with_default=True,
        use_nextest=False,
        all_features=False,
        all_targets=False,
        doctests=False,
        allow_no_tests=False,
        extra_cargo_args=("--exclude", "rustc-proxy"),
    )
    cucumber = run_rust_module.CucumberSelection(
        enabled=case.enabled,
        features=case.features_path,
        args="--tag fast",
    )
    run_rust_module._run_optional_cucumber_coverage(
        targets, selection, cucumber, {"CARGO_PROFILE_DEV_CODEGEN_BACKEND": "llvm"}
    )
    assert len(calls) == case.expected_calls


def test_run_cargo_windows_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` raises on non-zero exit code on Windows."""
    import typer as real_typer

    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mod.typer, "Exit", real_typer.Exit)

    monkeypatch.setattr(
        mod, "cargo", _make_fake_cargo("out-line\n", "err-line\n", returncode=1)
    )
    with pytest.raises(mod.typer.Exit) as excinfo:
        mod._run_cargo([])
    # click.exceptions.Exit exposes ``exit_code``; SystemExit uses ``code``.
    assert _exit_code(excinfo.value) == 1


class _WindowsPumpFakeProc:
    """Minimal subprocess test double for Windows timeout handling."""

    def __init__(self) -> None:
        """Initialize the stub with captured output streams."""
        self.stdout = io.StringIO("out-line\n")
        self.stderr = io.StringIO("err-line\n")
        self.killed = False
        self.waited = False

    def poll(self) -> None:
        """Report that the process is still running."""

    def kill(self) -> None:
        """Record that the process was killed."""
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        """Record the wait and return success."""
        _ = timeout
        self.waited = True
        return 0


def test_run_cargo_windows_pump_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` enforces the wait timeout on Windows pump threads."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    messages: list[tuple[str, bool]] = []

    def fake_echo(message: str, *, err: bool = False, nl: bool = True) -> None:
        """Record ``message`` and whether it went to stderr, ignoring ``nl``."""
        _ = nl
        messages.append((message, err))

    monkeypatch.setattr(mod.typer, "echo", fake_echo)
    monkeypatch.setenv("RUN_RUST_CARGO_WAIT_TIMEOUT", "1")
    monkeypatch.setattr(mod.threading, "Thread", _WindowsPumpTimeoutFakeThread)
    time_values = iter([0.0, 0.0, 1.0])
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(time_values))
    fake_proc = _WindowsPumpFakeProc()
    monkeypatch.setattr(mod, "cargo", _WindowsPumpTimeoutFakeCargoCommand(fake_proc))

    with pytest.raises(mod.typer.Exit) as excinfo:
        mod._run_cargo(["llvm-cov"])

    assert _exit_code(excinfo.value) == 1
    assert fake_proc.killed
    assert fake_proc.waited
    _assert_watchdog_expiry(messages, budget=1.0)


def test_run_cargo_windows_pump_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` re-raises exceptions from pump threads on Windows."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_args, **_kwargs: None)

    class BoomIO(io.StringIO):
        """Stream stub whose ``readline`` always raises."""

        def readline(self) -> str:
            """Raise a runtime error when the pump reads a line."""
            message = "boom in pump"
            raise RuntimeError(message)

    fake_cargo = _make_fake_cargo(BoomIO(), io.StringIO(""), track_lifecycle=True)
    monkeypatch.setattr(mod, "cargo", fake_cargo)
    with pytest.raises(RuntimeError, match="boom in pump"):
        mod._run_cargo([])
    proc = fake_cargo.last_proc
    assert proc is not None
    assert proc.killed
    assert proc.waited


def test_run_cargo_windows_none_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` fails when stdout is missing on Windows."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_args, **_kwargs: None)

    fake_cargo = _make_fake_cargo(None, "err-line\n")
    monkeypatch.setattr(mod, "cargo", fake_cargo)
    with pytest.raises(mod.typer.Exit):
        mod._run_cargo([])
    proc = fake_cargo.last_proc
    assert proc is not None
    assert proc.stderr is not None
    assert proc.stderr.closed


def test_run_cargo_windows_none_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_run_cargo`` fails when stderr is missing on Windows."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_args, **_kwargs: None)

    fake_cargo = _make_fake_cargo("out-line\n", None)
    monkeypatch.setattr(mod, "cargo", fake_cargo)
    with pytest.raises(mod.typer.Exit):
        mod._run_cargo([])
    proc = fake_cargo.last_proc
    assert proc is not None
    assert proc.stdout is not None
    assert proc.stdout.closed


def test_run_cargo_stream_close_error_suppressed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Errors closing streams are suppressed during cleanup."""
    mod = load_script_module(monkeypatch, "run_rust")
    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.typer, "echo", lambda *_args, **_kwargs: None)

    class ExplodingStream(io.StringIO):
        """String stream that raises after being closed."""

        def __init__(self, value: str) -> None:
            """Initialize the stream with the provided text."""
            super().__init__(value)
            self.close_calls = 0

        def close(self) -> None:
            """Close the stream, then raise a cleanup error."""
            self.close_calls += 1
            super().close()
            message = "close failure"
            raise RuntimeError(message)

    stdout = ExplodingStream("out-line\n")
    stderr = io.StringIO("err-line\n")
    fake_cargo = _make_fake_cargo(stdout, stderr)
    monkeypatch.setattr(mod, "cargo", fake_cargo)

    result = mod._run_cargo(["llvm-cov"])

    assert result == "out-line"
    assert stdout.close_calls >= 1
    assert stdout.closed
    assert stderr.closed


def test_run_rust_with_cucumber(tmp_path: Path, shell_stubs: StubManager) -> None:
    """``run_rust.py`` runs cucumber scenarios when requested."""
    out = tmp_path / "cov.lcov"
    gh = tmp_path / "gh.txt"

    cuc_file = out.with_name(f"{out.stem}.cucumber{out.suffix}")
    out.write_text("TN:test\nend_of_record\n")
    cuc_file.write_text("TN:cuke\nend_of_record\n")

    shell_stubs.register(
        "cargo",
        default=DefaultResponse(stdout="Coverage: 100%\n"),
    )

    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "lcov",
        "DETECTED_CARGO_MANIFEST": "rust-toy-app/Cargo.toml",
        "INPUT_FEATURES": "",
        "INPUT_WITH_DEFAULT_FEATURES": "true",
        "INPUT_USE_CARGO_NEXTEST": "false",
        "INPUT_WITH_CUCUMBER_RS": "true",
        "INPUT_CUCUMBER_RS_FEATURES": "tests/features",
        "INPUT_CUCUMBER_RS_ARGS": "--tag fast",
        "INPUT_EXTRA_CARGO_ARGS": "--exclude rustc-proxy",
        "GITHUB_OUTPUT": str(gh),
    }

    script = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"
    returncode, _, _ = run_script(script, env)
    assert returncode == 0

    calls = shell_stubs.calls_of("cargo")
    assert len(calls) == 2
    assert calls[0].argv == [
        "llvm-cov",
        "--manifest-path",
        "rust-toy-app/Cargo.toml",
        "--workspace",
        "--exclude",
        "rustc-proxy",
        "--lcov",
        "--output-path",
        str(out),
    ]
    cuc_file = out.with_name(f"{out.stem}.cucumber{out.suffix}")
    expected_second = [
        "llvm-cov",
        "--manifest-path",
        "rust-toy-app/Cargo.toml",
        "--workspace",
        "--exclude",
        "rustc-proxy",
        "--lcov",
        "--output-path",
        str(cuc_file),
        "--",
        "--test",
        "cucumber",
        "--",
        "cucumber",
        "--features",
        "tests/features",
        "--tag",
        "fast",
    ]
    assert calls[1].argv == expected_second
    assert out.read_text() == "TN:test\nend_of_record\nTN:cuke\nend_of_record\n"
    assert not cuc_file.exists()


def test_run_rust_with_cucumber_nextest(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cucumber coverage works when cargo-nextest is enabled."""
    out = tmp_path / "cov.lcov"
    gh = tmp_path / "gh.txt"

    cuc_file = out.with_name(f"{out.stem}.cucumber{out.suffix}")
    out.write_text("TN:test\nend_of_record\n")
    cuc_file.write_text("TN:cuke\nend_of_record\n")

    shell_stubs.register(
        "cargo",
        default=DefaultResponse(stdout="Coverage: 100%\n"),
    )

    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "lcov",
        "DETECTED_CARGO_MANIFEST": "rust-toy-app/Cargo.toml",
        "INPUT_FEATURES": "",
        "INPUT_WITH_DEFAULT_FEATURES": "true",
        "INPUT_USE_CARGO_NEXTEST": "true",
        "INPUT_WITH_CUCUMBER_RS": "true",
        "INPUT_CUCUMBER_RS_FEATURES": "tests/features",
        "INPUT_CUCUMBER_RS_ARGS": "--tag fast",
        "GITHUB_OUTPUT": str(gh),
    }

    monkeypatch.chdir(tmp_path)
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"
    returncode, _, _ = run_script(script, env)
    assert returncode == 0

    calls = shell_stubs.calls_of("cargo")
    assert len(calls) == 2
    assert calls[0].argv[0] == "llvm-cov"
    assert calls[0].argv[1] == "nextest"
    assert calls[1].argv[0] == "llvm-cov"
    assert calls[1].argv[1] == "nextest"
    assert "--manifest-path" in calls[0].argv
    assert "--manifest-path" in calls[1].argv
    assert "rust-toy-app/Cargo.toml" in calls[0].argv
    assert "rust-toy-app/Cargo.toml" in calls[1].argv
    assert out.read_text() == "TN:test\nend_of_record\nTN:cuke\nend_of_record\n"
    assert not cuc_file.exists()
    assert not (tmp_path / ".config" / "nextest.toml").exists()


def test_run_rust_with_cucumber_cobertura(
    tmp_path: Path, shell_stubs: StubManager
) -> None:
    """Cobertura format merges cucumber coverage using ``merge-cobertura``."""
    out = tmp_path / "cov.xml"
    gh = tmp_path / "gh.txt"

    cuc_file = out.with_name(f"{out.stem}.cucumber{out.suffix}")
    out.write_text("<cov/>")
    cuc_file.write_text("<cuke/>")

    shell_stubs.register(
        "cargo",
        default=DefaultResponse(stdout="Coverage: 100%\n"),
    )
    shell_stubs.register(
        "uvx",
        variants=[
            {
                "match": ["merge-cobertura", str(out), str(cuc_file)],
                "stdout": "<coverage lines-covered='1' lines-valid='1'/>",
            }
        ],
    )

    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "cobertura",
        "DETECTED_CARGO_MANIFEST": "rust-toy-app/Cargo.toml",
        "INPUT_FEATURES": "",
        "INPUT_WITH_DEFAULT_FEATURES": "true",
        "INPUT_USE_CARGO_NEXTEST": "false",
        "INPUT_WITH_CUCUMBER_RS": "true",
        "INPUT_CUCUMBER_RS_FEATURES": "tests/features",
        "INPUT_CUCUMBER_RS_ARGS": "",
        "GITHUB_OUTPUT": str(gh),
    }

    script = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"
    returncode, _, _ = run_script(script, env)
    assert returncode == 0

    uvx_calls = shell_stubs.calls_of("uvx")
    assert uvx_calls
    assert uvx_calls[0].argv == ["merge-cobertura", str(out), str(cuc_file)]
    assert out.read_text() == "<coverage lines-covered='1' lines-valid='1'/>"
    assert not cuc_file.exists()


def test_run_rust_with_cucumber_cobertura_merge_failure(
    tmp_path: Path, shell_stubs: StubManager
) -> None:
    """Failures from ``merge-cobertura`` exit with its code."""
    out = tmp_path / "cov.xml"
    gh = tmp_path / "gh.txt"

    cuc_file = out.with_name(f"{out.stem}.cucumber{out.suffix}")
    out.write_text("<cov/>")
    cuc_file.write_text("<cuke/>")

    shell_stubs.register(
        "cargo",
        default=DefaultResponse(stdout="Coverage: 100%\n"),
    )
    shell_stubs.register(
        "uvx",
        variants=[
            {
                "match": ["merge-cobertura", str(out), str(cuc_file)],
                "stderr": "oops",
                "exit_code": 3,
            }
        ],
    )

    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "cobertura",
        "DETECTED_CARGO_MANIFEST": "rust-toy-app/Cargo.toml",
        "INPUT_FEATURES": "",
        "INPUT_WITH_DEFAULT_FEATURES": "true",
        "INPUT_USE_CARGO_NEXTEST": "false",
        "INPUT_WITH_CUCUMBER_RS": "true",
        "INPUT_CUCUMBER_RS_FEATURES": "tests/features",
        "INPUT_CUCUMBER_RS_ARGS": "",
        "GITHUB_OUTPUT": str(gh),
    }

    script = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"
    returncode, _, stderr = run_script(script, env)
    assert returncode == 3
    assert "merge-cobertura failed" in stderr
    assert cuc_file.exists()


def test_run_rust_failure(tmp_path: Path, shell_stubs: StubManager) -> None:
    """``run_rust.py`` propagates cargo failures."""
    shell_stubs.register(
        "cargo",
        default=DefaultResponse(stderr="boom", exit_code=2),
    )
    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(tmp_path / "out"),
        "DETECTED_LANG": "rust",
        "DETECTED_FMT": "lcov",
        "DETECTED_CARGO_MANIFEST": "rust-toy-app/Cargo.toml",
        "INPUT_USE_CARGO_NEXTEST": "false",
        "GITHUB_OUTPUT": str(tmp_path / "gh.txt"),
    }
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_rust.py"
    returncode, _, stderr = run_script(script, env)
    assert returncode == 2
    assert "llvm-cov" in stderr
    assert "failed with code 2" in stderr


def test_merge_cobertura(tmp_path: Path, shell_stubs: StubManager) -> None:
    """``merge_cobertura.py`` merges two files and removes them."""
    rust = tmp_path / "r.xml"
    py = tmp_path / "p.xml"
    rust.write_text("<r/>")
    py.write_text("<p/>")
    out = tmp_path / "merged.xml"

    shell_stubs.register(
        "uvx",
        variants=[
            {
                "match": ["merge-cobertura", str(rust), str(py)],
                "stdout": "<merged/>",
            }
        ],
    )

    env = {
        **shell_stubs.env,
        "RUST_FILE": str(rust),
        "PYTHON_FILE": str(py),
        "OUTPUT_PATH": str(out),
    }
    script = Path(__file__).resolve().parents[1] / "scripts" / "merge_cobertura.py"
    returncode, _, _ = run_script(script, env)
    assert returncode == 0
    assert out.read_text() == "<merged/>"
    assert not rust.exists()
    assert not py.exists()
    calls = shell_stubs.calls_of("uvx")
    assert calls
    assert calls[0].argv[:1] == ["merge-cobertura"]


@pytest.mark.parametrize(
    ("content", "label"),
    [
        ("LF:0\nLH:0\n", "zero_lines"),
        ("", "empty_file"),
        ("LF:100\n", "missing_lh_tag"),
        ("LF:abc\nLH:xyz\n", "malformed_values"),
    ],
)
def test_lcov_returns_zero_for_degenerate_files(
    tmp_path: Path,
    run_rust_module: ModuleType,
    content: str,
    label: str,
) -> None:
    """``get_line_coverage_percent_from_lcov`` returns 0.00 for degenerate inputs."""
    lcov = tmp_path / f"{label}.lcov"
    lcov.write_text(content)
    assert run_rust_module.get_line_coverage_percent_from_lcov(lcov) == "0.00"


def test_lcov_file_missing(tmp_path: Path, run_rust_module: ModuleType) -> None:
    """Non-existent file triggers ``SystemExit``."""
    with pytest.raises(run_rust_module.typer.Exit) as excinfo:
        run_rust_module.get_line_coverage_percent_from_lcov(tmp_path / "nope.lcov")
    assert _exit_code(excinfo.value) == 1


def test_lcov_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_rust_module: ModuleType,
) -> None:
    """Unreadable file triggers ``SystemExit``."""
    lcov = tmp_path / "deny.lcov"
    lcov.write_text("LF:1\nLH:1\n")

    def bad_read_text(*_: object, **__: object) -> str:
        """Raise ``PermissionError`` in place of reading any file."""
        message = "nope"
        raise PermissionError(message)

    monkeypatch.setattr(Path, "read_text", bad_read_text, raising=False)
    with pytest.raises(run_rust_module.typer.Exit) as excinfo:
        run_rust_module.get_line_coverage_percent_from_lcov(lcov)
    assert _exit_code(excinfo.value) == 1


@pytest.fixture
def run_python_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Return a freshly loaded ``run_python`` module for testing."""
    return load_script_module(monkeypatch, "run_python")


def _coverage_python(run_python_module: ModuleType) -> str:
    """Return the expected throwaway venv Python path."""
    if sys.platform == "win32":
        return str(run_python_module.COVERAGE_VENV / "Scripts" / "python.exe")
    return str(run_python_module.COVERAGE_VENV / "bin" / "python")


def _set_fake_coverage_python_cmd(
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> str:
    """Patch the coverage Python command helper to avoid creating a venv."""
    python = _coverage_python(run_python_module)
    monkeypatch.setattr(
        run_python_module,
        "_coverage_python_cmd",
        lambda _interpreter="": local[python],
    )
    # The run environment is derived from the same interpreter, so the fake has
    # to stand in for both or the coverage run would build a real venv.
    monkeypatch.setattr(
        run_python_module,
        "_coverage_venv_python",
        lambda _interpreter="": python,
    )
    return python


def _assert_python_command_structure(parts: list[str]) -> None:
    """Verify common venv Python command structure with slipcover and pytest."""
    assert Path(parts[0]).stem == "python"
    slip_idx = parts.index("-m", 1)
    assert parts[slip_idx : slip_idx + 2] == ["-m", "slipcover"]
    pytest_idx = parts.index("pytest")
    assert "--branch" in parts[slip_idx + 2 : pytest_idx]
    assert parts[pytest_idx - 1 : pytest_idx + 2] == ["-m", "pytest", "-v"]


def _assert_coverage_python_path(actual: str, expected: str) -> None:
    """Assert that a formulated command points at the coverage venv Python."""
    actual_path = Path(actual)
    expected_path = Path(expected)
    assert actual_path.parts[-3:-1] == expected_path.parts[-3:-1]
    assert actual_path.stem == expected_path.stem


def _assert_tokens_in_order(parts: list[str], *tokens: str) -> None:
    """Assert that ``tokens`` appear in ``parts`` while preserving order."""
    iterator = iter(parts)
    for token in tokens:
        for part in iterator:
            if part == token:
                break
        else:  # pragma: no cover - AssertionError path
            message = f"{token!r} not found after prior tokens {tokens!r}"
            pytest.fail(message)


def _assert_flag_value_pair(parts: list[str], flag: str, value: str) -> None:
    """Assert that ``flag`` is immediately followed by ``value`` in ``parts``."""
    for candidate in itertools.pairwise(parts):
        if candidate == (flag, value):
            return
    message = f"{flag!r} not paired with {value!r}"
    pytest.fail(message)


def _is_uv_venv_invocation(parts: list[str]) -> bool:
    """Return True when the command parts represent a ``uv venv`` call."""
    return len(parts) > 1 and parts[1] == "venv"


@dataclasses.dataclass
class VenvTestSetup:
    """Scaffolding returned by _setup_coverage_venv_test for venv tests."""

    coverage_venv: Path
    recorded: list[list[str]] = dataclasses.field(default_factory=list)


def _setup_coverage_venv_test(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    python_to_create: str | None = "bin/python",
) -> VenvTestSetup:
    """Patch COVERAGE_VENV and run_cmd; return shared test scaffolding.

    Parameters
    ----------
    python_to_create:
        Relative POSIX path inside the venv to create when ``uv venv``
        is recorded. Pass ``None`` to skip creation (reuse scenario).
    """
    coverage_venv = tmp_path / ".venv-coverage"
    setup = VenvTestSetup(coverage_venv=coverage_venv)

    def fake_run_cmd(cmd: object, *_args: object, **_kwargs: object) -> None:
        """Record the command and create the venv Python for a ``uv venv`` call.

        The Python file is created only when ``python_to_create`` is set. Other
        commands are only recorded.
        """
        parts = list(cmd.formulate())  # type: ignore[attr-defined]
        setup.recorded.append(parts)
        if python_to_create is not None and _is_uv_venv_invocation(parts):
            python_path = coverage_venv / python_to_create
            python_path.parent.mkdir(parents=True, exist_ok=True)
            python_path.touch()

    monkeypatch.setattr(run_python_module, "COVERAGE_VENV", coverage_venv)
    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    return setup


def test_ensure_coverage_venv_returns_coverage_python(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper creates the throwaway coverage venv and returns its Python."""
    setup = _setup_coverage_venv_test(tmp_path, run_python_module, monkeypatch)

    python = run_python_module._ensure_coverage_venv()
    expected_python = (setup.coverage_venv / "bin" / "python").resolve()

    assert python == str(expected_python)
    assert len(setup.recorded) == 3
    venv_parts = setup.recorded[0]
    assert Path(venv_parts[0]).stem == "uv"
    assert venv_parts[1:] == ["venv", str(setup.coverage_venv)]
    sync_parts = setup.recorded[1]
    assert sync_parts[1:] == ["sync", "--inexact", "--python", python]
    install_parts = setup.recorded[2]
    assert install_parts[1:5] == [
        "pip",
        "install",
        "--python",
        str(expected_python),
    ]


def test_ensure_coverage_venv_reuses_existing_coverage_venv(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper does not recreate an existing coverage venv."""
    setup = _setup_coverage_venv_test(
        tmp_path, run_python_module, monkeypatch, python_to_create=None
    )
    python_path = setup.coverage_venv / "Scripts" / "python.exe"
    python_path.parent.mkdir(parents=True)
    python_path.touch()

    assert run_python_module._ensure_coverage_venv() == str(python_path.resolve())
    assert len(setup.recorded) == 2
    assert setup.recorded[0][1:] == [
        "sync",
        "--inexact",
        "--python",
        str(python_path.resolve()),
    ]
    assert setup.recorded[1][1:5] == [
        "pip",
        "install",
        "--python",
        str(python_path.resolve()),
    ]


def test_ensure_coverage_venv_rebuilds_an_existing_venv_for_an_explicit_interpreter(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A leftover venv may sit on another Python, so an explicit one rebuilds it."""
    setup = _setup_coverage_venv_test(tmp_path, run_python_module, monkeypatch)
    stale = setup.coverage_venv / "bin" / "python"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")

    run_python_module._ensure_coverage_venv("/py/bin/python3.13")

    assert setup.recorded[0][1:] == [
        "venv",
        "--python",
        "/py/bin/python3.13",
        str(setup.coverage_venv),
    ]
    assert stale.read_text(encoding="utf-8") == "", (
        "the stale interpreter must be replaced"
    )


def test_ensure_coverage_venv_recovers_from_broken_cache(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper recreates a venv whose Python executable is absent."""
    setup = _setup_coverage_venv_test(tmp_path, run_python_module, monkeypatch)
    setup.coverage_venv.mkdir(parents=True)  # broken: dir present, no binary

    python = run_python_module._ensure_coverage_venv()

    venv_calls = [r for r in setup.recorded if len(r) > 1 and r[1] == "venv"]
    assert len(venv_calls) == 1
    assert python == str((setup.coverage_venv / "bin" / "python").resolve())
    assert setup.recorded[-2][1:] == ["sync", "--inexact", "--python", python]
    assert setup.recorded[-1][1:5] == [
        "pip",
        "install",
        "--python",
        python,
    ]


def test_find_coverage_python_returns_none_when_no_executable(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_find_coverage_python() returns None when no binary exists."""
    coverage_venv = tmp_path / ".venv-coverage"
    coverage_venv.mkdir(parents=True)
    monkeypatch.setattr(run_python_module, "COVERAGE_VENV", coverage_venv)

    assert run_python_module._find_coverage_python() is None


def test_find_coverage_python_returns_absolute_path(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_find_coverage_python() resolves relative venv paths before returning."""
    monkeypatch.chdir(tmp_path)
    coverage_venv = Path(".venv-coverage")
    python = coverage_venv / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(run_python_module, "COVERAGE_VENV", coverage_venv)

    found = run_python_module._find_coverage_python()

    assert found is not None
    assert found == python.resolve()
    assert found.is_absolute()


def test_ensure_coverage_venv_keeps_symlinked_venv_python_path(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Do not resolve venv Python symlinks back to the system interpreter."""
    setup = _setup_coverage_venv_test(
        tmp_path, run_python_module, monkeypatch, python_to_create=None
    )
    system_python = tmp_path / "usr" / "bin" / "python3.12"
    system_python.parent.mkdir(parents=True)
    system_python.touch()
    venv_python = setup.coverage_venv / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.symlink_to(system_python)
    expected_python = venv_python.absolute()

    assert run_python_module._ensure_coverage_venv() == str(expected_python)

    assert expected_python != system_python.resolve()
    assert len(setup.recorded) == 2
    assert setup.recorded[0][1:] == [
        "sync",
        "--inexact",
        "--python",
        str(expected_python),
    ]
    assert setup.recorded[1][1:5] == [
        "pip",
        "install",
        "--python",
        str(expected_python),
    ]


def test_ensure_coverage_venv_raises_when_created_venv_has_no_python(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_ensure_coverage_venv() fails before sync/install if uv creates no Python."""
    setup = _setup_coverage_venv_test(
        tmp_path, run_python_module, monkeypatch, python_to_create=None
    )

    with pytest.raises(RuntimeError, match="Coverage venv Python executable not found"):
        run_python_module._ensure_coverage_venv()

    assert run_python_module._find_coverage_python() is None
    assert len(setup.recorded) == 1
    assert Path(setup.recorded[0][0]).stem == "uv"
    assert setup.recorded[0][1:] == ["venv", str(setup.coverage_venv)]
    assert not [r for r in setup.recorded if len(r) > 1 and r[1] == "sync"]
    assert not [
        r for r in setup.recorded if len(r) > 2 and r[1:3] == ["pip", "install"]
    ]


def _assert_venv_rebuild_commands(
    recorded: list[list[str]],
    coverage_venv: Path,
    python_path: Path,
) -> None:
    """Assert the three-command venv rebuild sequence: venv, sync, pip install."""
    assert len(recorded) == 3
    assert recorded[0][1:] == ["venv", str(coverage_venv)]
    assert recorded[1][1:] == [
        "sync",
        "--inexact",
        "--python",
        str(python_path.resolve()),
    ]
    assert recorded[2][1:5] == [
        "pip",
        "install",
        "--python",
        str(python_path.resolve()),
    ]


def _assert_venv_default_python_rebuild(
    python: str,
    setup: VenvTestSetup,
) -> None:
    """Assert venv was rebuilt and Python resolved to the default POSIX path."""
    expected = setup.coverage_venv / "bin" / "python"
    assert python == str(expected.resolve())
    _assert_venv_rebuild_commands(setup.recorded, setup.coverage_venv, expected)


@pytest.mark.parametrize(
    "broken_state_kind",
    ["file", "symlink"],
    ids=["file-placeholder", "symlink-placeholder"],
)
def test_ensure_coverage_venv_replaces_broken_placeholder(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    broken_state_kind: str,
) -> None:
    """The helper removes file and symlink placeholders before recreating the venv."""
    setup = _setup_coverage_venv_test(tmp_path, run_python_module, monkeypatch)
    if broken_state_kind == "symlink":
        setup.coverage_venv.symlink_to(tmp_path / "not-a-venv")
    else:
        setup.coverage_venv.write_text("not a venv")

    python = run_python_module._ensure_coverage_venv()

    if broken_state_kind == "symlink":
        assert not setup.coverage_venv.is_symlink()
    _assert_venv_default_python_rebuild(python, setup)


def test_ensure_coverage_venv_recreates_invalid_python_candidate(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper rejects non-file Python placeholders before reuse."""
    setup = _setup_coverage_venv_test(
        tmp_path,
        run_python_module,
        monkeypatch,
        python_to_create="Scripts/python.exe",
    )
    (setup.coverage_venv / "bin" / "python").mkdir(parents=True)  # dir, not file

    assert run_python_module._ensure_coverage_venv() == str(
        (setup.coverage_venv / "Scripts" / "python.exe").resolve()
    )
    _assert_venv_rebuild_commands(
        setup.recorded,
        setup.coverage_venv,
        setup.coverage_venv / "Scripts" / "python.exe",
    )


def test_ensure_coverage_venv_targets_venv_python_for_tooling(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tooling installs into the throwaway venv instead of the system Python."""
    setup = _setup_coverage_venv_test(
        tmp_path, run_python_module, monkeypatch, python_to_create=None
    )
    python = setup.coverage_venv / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.touch()

    assert run_python_module._ensure_coverage_venv() == str(python.resolve())

    assert len(setup.recorded) == 2
    assert setup.recorded[0][1:] == [
        "sync",
        "--inexact",
        "--python",
        str(python.resolve()),
    ]
    parts = setup.recorded[1]
    assert Path(parts[0]).stem == "uv"
    assert parts[1:5] == ["pip", "install", "--python", str(python.resolve())]
    assert "--system" not in parts
    assert set(run_python_module.TOOLING_PACKAGES).issubset(parts)


def test_ensure_coverage_venv_sets_uv_project_environment_for_sync(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uv sync targets the coverage venv via UV_PROJECT_ENVIRONMENT."""
    setup = _setup_coverage_venv_test(
        tmp_path, run_python_module, monkeypatch, python_to_create=None
    )
    python = setup.coverage_venv / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.touch()
    sync_environment: list[str | None] = []

    def fake_run_cmd(cmd: object, *_args: object, **_kwargs: object) -> None:
        """Record the command, and ``UV_PROJECT_ENVIRONMENT`` for each ``uv sync``."""
        parts = list(cmd.formulate())  # type: ignore[attr-defined]
        setup.recorded.append(parts)
        if len(parts) > 1 and parts[1] == "sync":
            sync_environment.append(os.environ.get("UV_PROJECT_ENVIRONMENT"))

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    monkeypatch.delenv("UV_PROJECT_ENVIRONMENT", raising=False)

    assert run_python_module._ensure_coverage_venv() == str(python.resolve())

    assert sync_environment == [str(setup.coverage_venv.resolve())]
    assert "UV_PROJECT_ENVIRONMENT" not in os.environ


def test_coverage_python_cmd_prepares_tools_once(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The coverage Python command lazily creates and installs tooling once.

    It also reports the interpreter and the scripts directory it prepends, so a
    run log says which environment child executables resolve against.
    """
    coverage_venv = tmp_path / ".venv-coverage"
    python_path = coverage_venv / "bin" / "python"
    recorded: list[list[str]] = []

    def fake_run_cmd(cmd: object, *_args: object, **_kwargs: object) -> None:
        """Record the command, creating the venv Python on a ``uv venv`` call."""
        args = list(cmd.formulate())  # type: ignore[attr-defined]
        recorded.append(args)
        if len(args) > 1 and args[1] == "venv":
            python_path.parent.mkdir(parents=True)
            python_path.touch()

    monkeypatch.setattr(run_python_module, "COVERAGE_VENV", coverage_venv)
    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)

    first = run_python_module._coverage_python_cmd()
    second = run_python_module._coverage_python_cmd()

    assert first is second
    parts = list(first.formulate())
    _assert_coverage_python_path(parts[0], str(python_path.resolve()))
    path_entries = first.env["PATH"].split(os.pathsep)
    assert path_entries[0] == str(python_path.resolve().parent)
    stdout = capsys.readouterr().out
    scripts_dir = python_path.resolve().parent
    assert f"Coverage interpreter: {python_path.resolve()}" in stdout
    assert f"Coverage scripts directory prepended to PATH: {scripts_dir}" in stdout
    assert first.env["PATH"] not in stdout, (
        "the composed PATH is unbounded and must stay out of the log"
    )
    assert len(recorded) == 3
    assert recorded[0][1:] == ["venv", str(coverage_venv)]
    assert recorded[1][1:] == [
        "sync",
        "--inexact",
        "--python",
        str(python_path.resolve()),
    ]
    assert recorded[2][1:5] == [
        "pip",
        "install",
        "--python",
        str(python_path.resolve()),
    ]


def test_coverage_cmd_uses_venv_python(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The helper wires slipcover/pytest through the throwaway venv."""
    python = _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    cmd = run_python_module.coverage_cmd_for_fmt("coveragepy", Path("coverage.dat"))
    parts = list(cmd.formulate())
    _assert_coverage_python_path(parts[0], python)
    _assert_python_command_structure(parts)


@dataclasses.dataclass(frozen=True)
class CoverageFmtSpec:
    """Pairs a coverage format name with the corresponding file suffix."""

    fmt: str
    suffix: str


def _get_coverage_cmd_parts(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    spec: CoverageFmtSpec,
) -> tuple[list[str], Path]:
    """Build coverage command for format and return parts and output path."""
    out = tmp_path / f"cov.{spec.suffix}"
    _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    cmd = run_python_module.coverage_cmd_for_fmt(spec.fmt, out)
    parts = list(cmd.formulate())
    _assert_python_command_structure(parts)
    return parts, out


def test_coverage_cmd_cobertura_uses_venv_python(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cobertura format invokes slipcover with ``--xml`` using the venv Python."""
    parts, out = _get_coverage_cmd_parts(
        tmp_path, run_python_module, monkeypatch, CoverageFmtSpec("cobertura", "xml")
    )
    assert parts.count("--xml") == 1
    _assert_tokens_in_order(parts, "--xml", "--out")
    _assert_flag_value_pair(parts, "--out", str(out))


def test_non_cobertura_formats_do_not_emit_cobertura_flags(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-Cobertura formats do not emit Cobertura output flags."""
    parts, out = _get_coverage_cmd_parts(
        tmp_path, run_python_module, monkeypatch, CoverageFmtSpec("coveragepy", "dat")
    )
    assert "--xml" not in parts
    assert str(out) not in parts
    assert "--out" not in parts


def test_pytest_xdist_is_installed_with_tooling(
    run_python_module: ModuleType,
) -> None:
    """``pytest-xdist`` ships alongside slipcover so ``-n`` is available."""
    assert "pytest-xdist" in run_python_module.TOOLING_PACKAGES


def test_coverage_args_omits_workers_when_empty(
    tmp_path: Path,
    run_python_module: ModuleType,
) -> None:
    """An empty workers value preserves the historical serial pytest call."""
    args = run_python_module._coverage_args("cobertura", tmp_path / "cov.xml", "")
    assert "-n" not in args


@pytest.mark.parametrize("python_source", ["", "   ", "\t"])
def test_coverage_args_omits_empty_python_source(
    tmp_path: Path,
    run_python_module: ModuleType,
    python_source: str,
) -> None:
    """Empty and whitespace-only source scopes leave Slipcover unscoped."""
    args = run_python_module._coverage_args(
        "cobertura", tmp_path / "cov.xml", python_source=python_source
    )
    assert "--source" not in args
    assert args[2] == "--branch"


@pytest.mark.parametrize("python_source", ["episodic,alembic", "./lading"])
def test_coverage_args_preserves_python_source_before_branch(
    tmp_path: Path,
    run_python_module: ModuleType,
    python_source: str,
) -> None:
    """Source scopes remain one unchanged Slipcover argument before branching."""
    args = run_python_module._coverage_args(
        "cobertura", tmp_path / "cov.xml", python_source=python_source
    )
    assert args[2:5] == ["--source", python_source, "--branch"]


@pytest.mark.parametrize("raw", [",femtologging", "femtologging,", "one,,two", "a, ,b"])
def test_resolve_python_source_rejects_empty_entries(
    run_python_module: ModuleType,
    raw: str,
) -> None:
    """A non-empty source scope cannot contain an entry naming no directory."""
    with pytest.raises(ValueError, match="Empty entries are not allowed"):
        run_python_module._resolve_python_source(raw, Path.cwd())


@pytest.mark.parametrize(
    ("raw", "named"),
    [
        ("femtologging, generated", "' generated'"),
        ("femtologging ,generated", "'femtologging '"),
        ("\tfemtologging", "'\\tfemtologging'"),
    ],
)
def test_python_source_entries_refuse_surrounding_whitespace(
    run_python_module: ModuleType,
    raw: str,
    named: str,
) -> None:
    """A padded entry names a directory Slipcover will never find.

    Slipcover splits on commas and strips nothing, so accepting the entry
    would silently measure nothing for that path. The error names it.
    """
    with pytest.raises(ValueError, match="surrounding whitespace") as excinfo:
        run_python_module._python_source_entries(raw)
    assert named in str(excinfo.value), str(excinfo.value)


@pytest.mark.parametrize(
    "escape", ["parent", "absolute"], ids=["parent-directory", "absolute"]
)
def test_resolve_python_source_rejects_paths_outside_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
    escape: str,
) -> None:
    """A source that escapes the repository cannot become a Slipcover boundary."""
    project = tmp_path / "project"
    project.mkdir()
    foreign = tmp_path / "foreign-venv" / "site-packages"
    foreign.mkdir(parents=True)
    monkeypatch.chdir(project)
    raw = "../foreign-venv/site-packages" if escape == "parent" else str(foreign)

    with pytest.raises(ValueError, match="resolve inside the repository"):
        run_python_module._resolve_python_source(raw, Path.cwd())


def test_resolve_python_source_rejects_symlink_outside_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> None:
    """A repository-local symlink is judged by the directory it resolves to."""
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "foreign-venv").mkdir()
    (project / "linked").symlink_to(tmp_path / "foreign-venv")
    monkeypatch.chdir(project)

    with pytest.raises(ValueError, match="resolve inside the repository"):
        run_python_module._resolve_python_source("linked", project)


@pytest.mark.parametrize(
    "raw",
    [
        "femtologging",
        "./lading",
        "episodic,alembic",
        "src/../femtologging",
        "linked",
        "vendored/my package",
    ],
)
def test_resolve_python_source_accepts_paths_inside_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
    raw: str,
) -> None:
    """Paths that stay inside, including a ``..`` or a symlink that does, pass.

    The containment rule refuses a resolved location, not a spelling, so the
    same forms that escape above are accepted when they land inside.
    """
    project = tmp_path / "project"
    (project / "femtologging").mkdir(parents=True)
    (project / "linked").symlink_to(project / "femtologging")
    monkeypatch.chdir(project)

    resolved = run_python_module._resolve_python_source(raw, project)
    assert resolved == raw, resolved


def test_an_absolute_entry_inside_the_repository_is_refused(
    tmp_path: Path,
    run_python_module: ModuleType,
) -> None:
    """The scope is repository-relative; an absolute path is refused as such.

    Slipcover would take an absolute entry as given, so one naming a
    directory inside the repository would still pass unchecked through a
    containment rule that only asked where the path resolves.
    """
    inside = tmp_path / "femtologging"
    inside.mkdir()

    with pytest.raises(ValueError, match="must be repository-relative"):
        run_python_module._resolve_python_source(str(inside), tmp_path)


@pytest.mark.parametrize(
    "error",
    [RuntimeError("Symlink loop from 'loop'"), OSError("resolution failed")],
    ids=["symlink-loop", "os-error"],
)
def test_an_unresolvable_entry_is_a_validation_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
    error: Exception,
) -> None:
    """A resolution failure takes the documented exit-2 path, not a traceback.

    Python 3.12 raises ``RuntimeError`` for a symlink loop, and ``main``
    catches only ``ValueError``; the failure is translated at the boundary.
    """

    def failing_resolve(self: Path, *_args: object, **_kwargs: object) -> Path:
        """Raise the configured error from ``Path.resolve``, whatever the path."""
        raise error

    monkeypatch.setattr(run_python_module.Path, "resolve", failing_resolve)

    with pytest.raises(ValueError, match="could not be resolved"):
        run_python_module._resolve_python_source("femtologging", tmp_path)


@pytest.mark.parametrize(
    "raw",
    ["one,,two", "femtologging, generated", "../elsewhere", "/abs,femtologging"],
    ids=["empty-entry", "padded-entry", "parent-escape", "absolute-entry"],
)
def test_the_source_diagnostics_are_stable(
    tmp_path: Path,
    run_python_module: ModuleType,
    raw: str,
    snapshot: SnapshotAssertion,
) -> None:
    """Each refusal's full message is the contract a caller reads in the log.

    Fixed inputs keep the snapshots free of temporary paths.
    """
    with pytest.raises(ValueError, match="Invalid python-source value") as excinfo:
        run_python_module._resolve_python_source(raw, tmp_path)
    assert str(excinfo.value) == snapshot


def test_the_outside_entries_are_named(
    tmp_path: Path,
    run_python_module: ModuleType,
) -> None:
    """Only the escaping entries are reported, judged against the given root."""
    inside_but_absolute = str(tmp_path / "femtologging")
    outside = run_python_module._sources_outside_repository(
        ("femtologging", "../elsewhere", "/abs", inside_but_absolute), tmp_path
    )
    assert outside == ("../elsewhere", "/abs", inside_but_absolute), outside


def test_python_source_excludes_foreign_venv_site_packages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> None:
    """Slipcover's source boundary rejects dependencies from a foreign venv."""
    project = tmp_path / "project"
    source_root = project / "femtologging"
    source_root.mkdir(parents=True)
    foreign_module = (
        tmp_path
        / "foreign-venv"
        / "lib"
        / "python3.14"
        / "site-packages"
        / "dependency"
        / "module.py"
    )
    foreign_module.parent.mkdir(parents=True)
    foreign_module.touch()
    monkeypatch.chdir(project)
    source = run_python_module._python_source_entries("femtologging")
    script = (
        "from pathlib import Path\n"
        "from slipcover.importer import FileMatcher\n"
        f"matcher = FileMatcher(sources={list(source)!r})\n"
        "assert matcher.matches(Path('femtologging/module.py'))\n"
        f"assert not matcher.matches(Path({str(foreign_module)!r}))\n"
    )

    result = run_plumbum_command(
        local["uv"]["run", "--with", "slipcover==1.1.0", "python", "-c", script],
        method="run",
    )

    assert source == ("femtologging",), source
    assert result[0] == 0, result[2]


@pytest.mark.parametrize("workers", ["auto", "logical", "4", "1"])
def test_coverage_args_appends_workers_flag(
    tmp_path: Path,
    run_python_module: ModuleType,
    workers: str,
) -> None:
    """Non-empty workers values append ``-n <workers>`` after pytest args."""
    args = run_python_module._coverage_args("cobertura", tmp_path / "cov.xml", workers)
    assert args[-2:] == ["-n", workers]
    pytest_idx = args.index("pytest")
    n_idx = args.index("-n")
    assert pytest_idx < n_idx


def test_coverage_cmd_for_fmt_threads_workers_through(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """coverage_cmd_for_fmt forwards ``workers`` into the slipcover argv."""
    _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    cmd = run_python_module.coverage_cmd_for_fmt("cobertura", tmp_path / "cov.xml", "2")
    parts = list(cmd.formulate())
    assert parts[-2:] == ["-n", "2"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        ("auto", "auto"),
        ("AUTO", "auto"),
        (" logical ", "logical"),
        ("4", "4"),
        ("1", "1"),
    ],
)
def test_parse_pytest_workers_returns_normalized_value(
    run_python_module: ModuleType,
    raw: str | None,
    expected: str,
) -> None:
    """The pure parser returns the same normalized value as the Typer wrapper."""
    assert run_python_module._parse_pytest_workers(raw) == expected


@pytest.mark.parametrize("raw", ["banana", "-1", "4.0", "auto2", "two", "0"])
def test_parse_pytest_workers_raises_value_error_on_invalid(
    run_python_module: ModuleType,
    raw: str,
) -> None:
    """Invalid inputs raise ValueError without any Typer side-effects."""
    with pytest.raises(ValueError, match="Invalid pytest-workers value") as excinfo:
        run_python_module._parse_pytest_workers(raw)
    message = str(excinfo.value)
    assert repr(raw) in message
    assert "positive integer" in message
    assert '"auto"' in message
    assert '"logical"' in message


_PYTEST_PARSER_SETTINGS = settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)

_WHITESPACE_ST = st.text(alphabet=" \t", max_size=4)

_SOURCE_NAME_ST = st.text(
    alphabet=st.characters(
        blacklist_characters=",",
        blacklist_categories=("Cs", "Cc"),
    ),
    min_size=1,
    max_size=12,
).filter(lambda name: name.strip())


_PADDED_SOURCE_ST = st.tuples(_SOURCE_NAME_ST, _WHITESPACE_ST, _WHITESPACE_ST)


@_PYTEST_PARSER_SETTINGS
@given(entries=st.lists(_PADDED_SOURCE_ST, min_size=1, max_size=6))
def test_python_source_entries_are_split_as_slipcover_splits(
    run_python_module: ModuleType,
    entries: list[tuple[str, str, str]],
) -> None:
    """Unpadded entries survive in order; any padding is refused.

    Slipcover splits the value on commas and strips nothing, so the entries
    validated are the entries it will read. A padded one names no directory
    Slipcover can find.
    """
    names = [name.strip() for name, _, _ in entries]
    parsed = run_python_module._python_source_entries(",".join(names))
    assert parsed == tuple(names), parsed

    padded = [f"{leading}{name}{trailing}" for name, leading, trailing in entries]
    if padded != names:
        with pytest.raises(ValueError, match="surrounding whitespace"):
            run_python_module._python_source_entries(",".join(padded))


@_PYTEST_PARSER_SETTINGS
@given(
    entries=st.lists(_PADDED_SOURCE_ST, min_size=1, max_size=5),
    blank=_WHITESPACE_ST,
    position=st.integers(min_value=0, max_value=5),
)
def test_python_source_entries_reject_generated_empty_entries(
    run_python_module: ModuleType,
    entries: list[tuple[str, str, str]],
    blank: str,
    position: int,
) -> None:
    """An empty or whitespace-only entry is refused wherever it appears."""
    padded = [f"{leading}{name}{trailing}" for name, leading, trailing in entries]
    padded.insert(min(position, len(padded)), blank)

    with pytest.raises(ValueError, match="Empty entries are not allowed"):
        run_python_module._python_source_entries(",".join(padded))


@_PYTEST_PARSER_SETTINGS
@given(
    name=st.sampled_from(["auto", "logical"]),
    upper_mask=st.integers(min_value=0, max_value=(1 << 7) - 1),
    pad_pair=st.tuples(_WHITESPACE_ST, _WHITESPACE_ST),
)
def test_parse_pytest_workers_normalizes_named_values(
    run_python_module: ModuleType,
    name: str,
    upper_mask: int,
    pad_pair: tuple[str, str],
) -> None:
    """Named values normalize to lowercase regardless of casing or padding."""
    leading, trailing = pad_pair
    mixed = "".join(
        ch.upper() if (upper_mask >> i) & 1 else ch for i, ch in enumerate(name)
    )
    raw = f"{leading}{mixed}{trailing}"
    assert run_python_module._parse_pytest_workers(raw) == name


@_PYTEST_PARSER_SETTINGS
@given(
    value=st.integers(min_value=1, max_value=10**9),
    leading=_WHITESPACE_ST,
    trailing=_WHITESPACE_ST,
)
def test_parse_pytest_workers_round_trips_positive_integers(
    run_python_module: ModuleType,
    value: int,
    leading: str,
    trailing: str,
) -> None:
    """Positive integer strings round-trip through the parser unchanged."""
    digits = str(value)
    raw = f"{leading}{digits}{trailing}"
    assert run_python_module._parse_pytest_workers(raw) == digits


@_PYTEST_PARSER_SETTINGS
@given(blank=_WHITESPACE_ST)
def test_parse_pytest_workers_treats_whitespace_only_as_empty(
    run_python_module: ModuleType,
    blank: str,
) -> None:
    """Whitespace-only strings (and the empty string) disable parallelism."""
    assert run_python_module._parse_pytest_workers(blank) == ""


@_PYTEST_PARSER_SETTINGS
@given(value=st.integers(max_value=0))
def test_parse_pytest_workers_rejects_non_positive_integers(
    run_python_module: ModuleType,
    value: int,
) -> None:
    """Zero and negative integers raise ValueError with the canonical message."""
    raw = str(value)
    with pytest.raises(ValueError, match="Invalid pytest-workers value"):
        run_python_module._parse_pytest_workers(raw)


def test_resolve_pytest_workers_defaults_to_auto_when_env_unset(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No CLI override and no env var falls back to the documented default."""
    monkeypatch.delenv("INPUT_PYTEST_WORKERS", raising=False)
    assert (
        run_python_module._resolve_pytest_workers(None)
        == run_python_module.DEFAULT_PYTEST_WORKERS
    )


def test_resolve_pytest_workers_reads_env_var(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The env var supplies the value when the CLI option is omitted."""
    monkeypatch.setenv("INPUT_PYTEST_WORKERS", "3")
    assert run_python_module._resolve_pytest_workers(None) == "3"


def test_resolve_pytest_workers_empty_env_disables_xdist(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty env value disables parallelism (does not fall back to auto)."""
    monkeypatch.setenv("INPUT_PYTEST_WORKERS", "")
    assert run_python_module._resolve_pytest_workers(None) == ""


def test_resolve_pytest_workers_cli_overrides_env(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI option takes precedence over the env var when supplied."""
    monkeypatch.setenv("INPUT_PYTEST_WORKERS", "auto")
    assert run_python_module._resolve_pytest_workers("") == ""
    assert run_python_module._resolve_pytest_workers("8") == "8"


def test_resolve_pytest_workers_raises_value_error_on_invalid_env(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid inputs propagate ValueError without Typer side-effects."""
    monkeypatch.setenv("INPUT_PYTEST_WORKERS", "banana")
    with pytest.raises(ValueError, match="Invalid pytest-workers value"):
        run_python_module._resolve_pytest_workers(None)


def test_resolve_python_source_defaults_to_empty(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset action input preserves the unscoped Slipcover default."""
    monkeypatch.delenv("INPUT_PYTHON_SOURCE", raising=False)
    assert run_python_module._resolve_python_source(None, Path.cwd()) == ""


@pytest.mark.parametrize("python_source", ["episodic,alembic", "./lading"])
def test_resolve_python_source_reads_action_env_unchanged(
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    python_source: str,
) -> None:
    """The named action environment value is preserved for Slipcover."""
    monkeypatch.setenv("INPUT_PYTHON_SOURCE", python_source)
    assert run_python_module._resolve_python_source(None, Path.cwd()) == python_source


def test_main_translates_invalid_workers_into_typer_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_python_module: ModuleType,
) -> None:
    """``main`` is the sole CLI boundary that converts ValueError into Exit(2)."""
    output = tmp_path / "cov.xml"
    output.write_text(
        "<coverage lines-covered='1' lines-valid='1' />",
        encoding="utf-8",
    )
    github_output = tmp_path / "gh.txt"

    def fake_run_cmd(*_args: object, **_kwargs: object) -> None:
        """Fail the test if a command is run, as worker validation should stop first."""
        pytest.fail("run_cmd must not be invoked when worker validation fails")

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    monkeypatch.delenv("INPUT_PYTEST_WORKERS", raising=False)

    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.main(
            output, "python", "cobertura", github_output, None, "banana"
        )
    assert _exit_code(excinfo.value) == 2
    assert "Invalid pytest-workers value" in capsys.readouterr().err


def test_main_rejects_invalid_source_before_coverage_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_python_module: ModuleType,
) -> None:
    """Malformed source input stops before Slipcover or venv setup can execute."""
    output = tmp_path / "cov.xml"
    github_output = tmp_path / "gh.txt"

    def fake_run_cmd(*_args: object, **_kwargs: object) -> None:
        """Fail the test if a command is run, as source validation should stop first."""
        pytest.fail("run_cmd must not be invoked when source validation fails")

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    monkeypatch.setenv("INPUT_PYTHON_SOURCE", "femtologging,,tests")

    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.main(output, "python", "cobertura", github_output)
    assert _exit_code(excinfo.value) == 2
    assert "Invalid python-source value" in capsys.readouterr().err


def test_main_judges_containment_against_the_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_python_module: ModuleType,
) -> None:
    """The action runs from the repository root, so that is the boundary.

    A ``..`` escape from it stops ``main`` before any coverage command runs.
    """
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)

    def fake_run_cmd(*_args: object, **_kwargs: object) -> None:
        """Fail the test if a command is run, as source validation should stop first."""
        pytest.fail("run_cmd must not be invoked when source validation fails")

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    monkeypatch.setenv("INPUT_PYTHON_SOURCE", "../outside")

    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.main(
            tmp_path / "cov.xml", "python", "cobertura", tmp_path / "gh.txt"
        )
    assert _exit_code(excinfo.value) == 2
    assert "resolve inside the repository" in capsys.readouterr().err


def test_tmp_coveragepy_xml_invokes_venv_python(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The coverage.py exporter also reuses the venv Python."""
    out = tmp_path / "coveragepy.dat"
    xml_path = out.with_suffix(".xml")
    recorded: dict[str, list[str]] = {}

    def fake_run_cmd(cmd: object, *_args: object, **_kwargs: object) -> None:
        """Record the command and write a ``<coverage/>`` document to ``xml_path``."""
        recorded["cmd"] = list(cmd.formulate())  # type: ignore[attr-defined]
        xml_path.write_text("<coverage/>", encoding="utf-8")

    run_python_module.run_cmd = fake_run_cmd  # type: ignore[assignment]

    python = _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    with run_python_module.tmp_coveragepy_xml(out) as generated:
        assert generated == xml_path
        assert xml_path.exists()

    assert not xml_path.exists()
    parts = recorded["cmd"]
    _assert_coverage_python_path(parts[0], python)
    assert parts[-5:] == ["-m", "coverage", "xml", "-o", str(xml_path)]


def test_run_python_cobertura_passes_out_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> None:
    """``main`` keeps Cobertura output wiring explicit when invoking slipcover."""
    output = tmp_path / "cov.xml"
    output.write_text(
        "<coverage lines-covered='1' lines-valid='1' />",
        encoding="utf-8",
    )
    github_output = tmp_path / "gh.txt"
    recorded: list[tuple[list[str], str | None]] = []

    def fake_run_cmd(cmd: object, *_args: object, **kwargs: object) -> None:
        """Record each command with its ``method`` keyword, or ``None`` if absent."""
        recorded.append(
            (list(cmd.formulate()), typ.cast("str | None", kwargs.get("method")))
        )  # type: ignore[attr-defined]

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    monkeypatch.delenv("INPUT_PYTHON_SOURCE", raising=False)

    run_python_module.main(output, "python", "cobertura", github_output, None)

    assert len(recorded) == 1
    parts = recorded[0][0]
    assert recorded[0][1] == "run_fg"
    _assert_python_command_structure(parts)
    _assert_tokens_in_order(parts, "--xml", "--out")
    _assert_flag_value_pair(parts, "--out", str(output))
    data = github_output.read_text().splitlines()
    assert f"file={output}" in data
    assert "percent=100.00" in data


@dataclasses.dataclass(frozen=True)
class _MainInputs:
    """Action inputs for one ``main`` invocation under a fake coverage command.

    ``python_source`` of ``None`` means the action environment does not carry
    the input at all, which is distinct from carrying an empty one.
    ``cli_python_source`` is the value passed as the command-line option, which
    takes precedence over the environment when both are present.
    """

    workers: str
    python_source: str | None = None
    cli_python_source: str | None = None


def _run_main_with_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
    inputs: _MainInputs,
) -> list[str]:
    """Invoke ``main`` under a fake coverage command and return the recorded argv.

    Sets up the Cobertura XML stub, patches ``run_cmd`` to record the invocation,
    patches the coverage-venv Python command, and clears ``INPUT_PYTEST_WORKERS``
    so the supplied workers value is the sole source of truth. Stdout capture
    is left to the caller via ``capsys``.
    """
    workers = inputs.workers
    python_source = inputs.python_source
    output = tmp_path / "cov.xml"
    output.write_text(
        "<coverage lines-covered='1' lines-valid='1' />",
        encoding="utf-8",
    )
    github_output = tmp_path / "gh.txt"
    recorded: list[list[str]] = []

    def fake_run_cmd(cmd: object, *_args: object, **_kwargs: object) -> None:
        """Record the command and return without running it."""
        recorded.append(list(cmd.formulate()))  # type: ignore[attr-defined]

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    monkeypatch.delenv("INPUT_PYTEST_WORKERS", raising=False)
    if python_source is None:
        monkeypatch.delenv("INPUT_PYTHON_SOURCE", raising=False)
    else:
        monkeypatch.setenv("INPUT_PYTHON_SOURCE", python_source)

    run_python_module.main(
        output,
        "python",
        "cobertura",
        github_output,
        None,
        workers,
        inputs.cli_python_source,
    )

    assert len(recorded) == 1, (
        f"expected exactly one coverage invocation, got {len(recorded)}"
    )
    return recorded[0]


def test_main_threads_pytest_workers_into_slipcover_argv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_python_module: ModuleType,
) -> None:
    """``main`` forwards the resolved workers value to slipcover's pytest argv."""
    parts = _run_main_with_inputs(
        tmp_path, monkeypatch, run_python_module, _MainInputs("3")
    )
    stdout = capsys.readouterr().out
    assert parts[-2:] == ["-n", "3"], (
        f"workers value must reach slipcover's pytest argv, got {parts!r}"
    )
    assert "Pytest workers: 3 (parallel via pytest-xdist)" in stdout


@pytest.mark.parametrize("python_source", ["episodic,alembic", "./lading"])
def test_main_threads_python_source_from_action_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
    python_source: str,
) -> None:
    """The action environment source reaches Slipcover before ``--branch``."""
    parts = _run_main_with_inputs(
        tmp_path,
        monkeypatch,
        run_python_module,
        _MainInputs("", python_source=python_source),
    )
    assert parts[3:6] == ["--source", python_source, "--branch"]


def test_main_prefers_the_cli_source_over_the_action_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> None:
    """An explicit command-line scope wins over the action environment.

    A caller running the script by hand must be able to override what the
    composite step exported, so the environment value must not appear at all.
    """
    parts = _run_main_with_inputs(
        tmp_path,
        monkeypatch,
        run_python_module,
        _MainInputs(
            "",
            python_source="./from-environment",
            cli_python_source="./from-cli",
        ),
    )
    assert parts[3:6] == ["--source", "./from-cli", "--branch"]
    assert "./from-environment" not in parts


@dataclasses.dataclass(frozen=True)
class _ScopeReportCase:
    """One source-scope input and the decision the run log must report."""

    python_source: str | None
    expected_scope: str


@pytest.mark.parametrize(
    "case",
    [
        _ScopeReportCase(None, "default"),
        _ScopeReportCase("", "default"),
        _ScopeReportCase("   ", "default"),
        _ScopeReportCase("./lading", "configured"),
    ],
    ids=["unset", "empty", "whitespace", "configured"],
)
def test_main_reports_the_source_scope_decision(
    tmp_path: Path,
    run_python_module: ModuleType,
    capsys: pytest.CaptureFixture[str],
    case: _ScopeReportCase,
) -> None:
    """The decision line says whether a scope was configured, not what it is.

    The scope reaches the run log once, inside the command line that the
    command logger already reports. The decision line itself stays bounded so
    the state is readable without parsing an argv.
    """
    with pytest.MonkeyPatch.context() as patch:
        _run_main_with_inputs(
            tmp_path,
            patch,
            run_python_module,
            _MainInputs("", python_source=case.python_source),
        )
    stdout = capsys.readouterr().out
    decision = next(
        line for line in stdout.splitlines() if line.startswith("Coverage command:")
    )
    assert f"source scope={case.expected_scope}" in decision
    if case.python_source and case.python_source.strip():
        assert case.python_source not in decision


def test_main_logs_serial_run_when_workers_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    run_python_module: ModuleType,
) -> None:
    """An empty workers value logs the serial-run notice and omits ``-n``."""
    parts = _run_main_with_inputs(
        tmp_path, monkeypatch, run_python_module, _MainInputs("")
    )
    stdout = capsys.readouterr().out
    assert "-n" not in parts
    assert "Pytest workers: disabled (serial pytest run)" in stdout


def test_cobertura_detail(tmp_path: Path, run_python_module: ModuleType) -> None:
    """``get_line_coverage_percent_from_cobertura`` handles per-line detail."""
    xml = tmp_path / "cov.xml"
    xml.write_text(
        """
<coverage>
  <packages>
    <package>
      <classes>
        <class>
          <lines>
            <line hits='1'/>
            <line hits='0'/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
        """
    )
    pct = run_python_module.get_line_coverage_percent_from_cobertura(xml)
    assert pct == "50.00"


def test_cobertura_root_totals(tmp_path: Path, run_python_module: ModuleType) -> None:
    """``get_line_coverage_percent_from_cobertura`` falls back to root totals."""
    xml = tmp_path / "root.xml"
    xml.write_text("<coverage lines-covered='81' lines-valid='100' />")
    pct = run_python_module.get_line_coverage_percent_from_cobertura(xml)
    assert pct == "81.00"


def test_cobertura_zero_lines(tmp_path: Path, run_python_module: ModuleType) -> None:
    """``get_line_coverage_percent_from_cobertura`` handles zero totals."""
    xml = tmp_path / "zero.xml"
    xml.write_text("<coverage lines-covered='0' lines-valid='0' />")
    pct = run_python_module.get_line_coverage_percent_from_cobertura(xml)
    assert pct == "0.00"


def test_cobertura_malformed_xml(tmp_path: Path, run_python_module: ModuleType) -> None:
    """Malformed XML raises ``typer.Exit``."""
    xml = tmp_path / "bad.xml"
    xml.write_text("<coverage>")
    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.get_line_coverage_percent_from_cobertura(xml)
    assert _exit_code(excinfo.value) == 1


def test_run_python_coveragepy_empty_xml(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> None:
    """Coverage.py format handles empty XML output and moves the data file."""
    output = tmp_path / "coveragepy.dat"
    github_output = tmp_path / "gh.txt"
    coverage_file = tmp_path / ".coverage"
    coverage_file.write_text("payload", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def fake_run_cmd(*_: object, **__: object) -> None:
        """Accept any command and do nothing."""
        return

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    python = _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    captured_python: list[str] = []

    @contextlib.contextmanager
    def fake_tmp_coveragepy_xml(
        _out: Path, _interpreter: str = ""
    ) -> typ.Iterator[Path]:
        """Yield an XML path holding a zero-line report, and remove it on exit.

        The coverage Python command's executable is appended to ``captured_python``.
        """
        captured_python.append(
            next(iter(run_python_module._coverage_python_cmd().formulate()))
        )
        xml_path = tmp_path / "coverage.xml"
        xml_path.write_text(
            "<coverage lines-covered='0' lines-valid='0' />",
            encoding="utf-8",
        )
        try:
            yield xml_path
        finally:
            xml_path.unlink(missing_ok=True)

    monkeypatch.setattr(
        run_python_module, "tmp_coveragepy_xml", fake_tmp_coveragepy_xml
    )

    run_python_module.main(output, "python", "coveragepy", github_output, None)

    assert len(captured_python) == 1
    _assert_coverage_python_path(captured_python[0], python)

    captured = capsys.readouterr()
    assert "Current coverage: 0.00%" in captured.out

    assert output.read_text(encoding="utf-8") == "payload"
    assert not coverage_file.exists()

    data = github_output.read_text(encoding="utf-8").splitlines()
    assert f"file={output}" in data
    assert "percent=0.00" in data


def test_main_echoes_previous_coverage_when_baseline_present(
    tmp_path: Path,
    run_python_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main() logs 'Previous coverage: ...%' when a baseline is provided."""
    monkeypatch.chdir(tmp_path)
    coverage_file = tmp_path / ".coverage"
    coverage_file.write_text("payload", encoding="utf-8")

    def fake_run_cmd(_cmd: object, **_kw: object) -> None:
        """Accept any command and do nothing."""

    @contextlib.contextmanager
    def fake_tmp_coveragepy_xml(
        out: Path, _interpreter: str = ""
    ) -> typ.Iterator[Path]:
        """Yield an ``.xml`` path beside ``out`` holding one covered line.

        The file is removed when the context exits, and ``_interpreter`` is ignored.
        """
        xml = out.with_suffix(".xml")
        xml.write_text(
            "<coverage lines-covered='1' lines-valid='1'/>", encoding="utf-8"
        )
        try:
            yield xml
        finally:
            xml.unlink(missing_ok=True)

    def fake_read_previous_coverage(_baseline: Path | None) -> float | None:
        """Return a fixed previous coverage of 42.0, ignoring the baseline."""
        return 42.0

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    monkeypatch.setattr(
        run_python_module, "tmp_coveragepy_xml", fake_tmp_coveragepy_xml
    )
    monkeypatch.setattr(
        run_python_module, "read_previous_coverage", fake_read_previous_coverage
    )
    _set_fake_coverage_python_cmd(monkeypatch, run_python_module)

    out = tmp_path / "cov.dat"
    gh = tmp_path / "gh.txt"
    run_python_module.main(
        output_path=out,
        lang="python",
        fmt="coveragepy",
        github_output=gh,
        baseline_file=tmp_path / "baseline.txt",
    )

    captured = capsys.readouterr()
    assert "Previous coverage: 42.0%" in captured.out


def test_run_python_coveragepy_malformed_xml_exits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_python_module: ModuleType,
) -> None:
    """Malformed coverage.py XML propagates Typer exits."""
    output = tmp_path / "coveragepy.dat"
    github_output = tmp_path / "gh.txt"
    coverage_file = tmp_path / ".coverage"
    coverage_file.write_text("payload", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def fake_run_cmd(*_: object, **__: object) -> None:
        """Accept any command and do nothing."""
        return

    monkeypatch.setattr(run_python_module, "run_cmd", fake_run_cmd)
    python = _set_fake_coverage_python_cmd(monkeypatch, run_python_module)
    captured_python: list[str] = []

    @contextlib.contextmanager
    def fake_tmp_coveragepy_xml(
        _out: Path, _interpreter: str = ""
    ) -> typ.Iterator[Path]:
        """Yield an ``.xml`` path holding an unclosed ``<coverage>`` element.

        The coverage Python command's executable is appended to ``captured_python``,
        and the file is removed when the context exits.
        """
        captured_python.append(
            next(iter(run_python_module._coverage_python_cmd().formulate()))
        )
        xml_path = tmp_path / "coverage.xml"
        xml_path.write_text("<coverage>", encoding="utf-8")
        try:
            yield xml_path
        finally:
            xml_path.unlink(missing_ok=True)

    monkeypatch.setattr(
        run_python_module, "tmp_coveragepy_xml", fake_tmp_coveragepy_xml
    )

    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.main(output, "python", "coveragepy", github_output, None)

    assert len(captured_python) == 1
    _assert_coverage_python_path(captured_python[0], python)

    assert _exit_code(excinfo.value) == 1
    assert coverage_file.exists()
    assert not github_output.exists()


def test_cobertura_missing_file(tmp_path: Path, run_python_module: ModuleType) -> None:
    """Missing Cobertura files raise ``typer.Exit``."""
    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.get_line_coverage_percent_from_cobertura(
            tmp_path / "absent.xml"
        )
    assert _exit_code(excinfo.value) == 1


def test_cobertura_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run_python_module: ModuleType,
) -> None:
    """Permission errors when reading Cobertura files raise ``typer.Exit``."""
    xml = tmp_path / "nope.xml"
    xml.write_text("<coverage/>")

    def raise_permission_error(*_: object, **__: object) -> object:
        """Raise ``PermissionError`` in place of any call."""
        message = "denied"
        raise PermissionError(message)

    import coverage_parsers

    monkeypatch.setattr(coverage_parsers.etree, "parse", raise_permission_error)

    with pytest.raises(run_python_module.typer.Exit) as excinfo:
        run_python_module.get_line_coverage_percent_from_cobertura(xml)
    assert _exit_code(excinfo.value) == 1


# ---------------------------------------------------------------------------
# Integration tests - run_python.py via run_script()
# ---------------------------------------------------------------------------


def _generate_coverage_action() -> dict[str, object]:
    """Return the generate-coverage action contract."""
    action = Path(__file__).resolve().parents[1] / "action.yml"
    with action.open(encoding="utf-8") as stream:
        loaded = yaml.safe_load(stream)
    assert isinstance(loaded, dict)
    return loaded


def _generate_coverage_steps() -> list[dict[str, object]]:
    """Return the generate-coverage action steps."""
    runs = _generate_coverage_action().get("runs")
    assert isinstance(runs, dict)
    steps = runs.get("steps")
    assert isinstance(steps, list)
    assert all(isinstance(step, dict) for step in steps)
    return typ.cast("list[dict[str, object]]", steps)


def _generate_coverage_step(step_name: str) -> dict[str, object]:
    """Return a named generate-coverage action step."""
    step = next(
        (
            step
            for step in _generate_coverage_steps()
            if isinstance(step, dict) and step.get("name") == step_name
        ),
        None,
    )
    assert step is not None, f"Missing generate-coverage step: {step_name}"
    return step


def test_generate_coverage_extra_cargo_args_action_contract() -> None:
    """The action declares and forwards the extra Cargo argument input."""
    action = _generate_coverage_action()
    inputs = action.get("inputs")
    assert isinstance(inputs, dict)
    assert "extra-cargo-args" in inputs
    assert inputs["extra-cargo-args"]["required"] is False

    rust_step = next(
        (step for step in _generate_coverage_steps() if step.get("id") == "rust"),
        None,
    )
    assert rust_step is not None, "Missing generate-coverage Rust step"
    env = rust_step.get("env")
    assert isinstance(env, dict)
    assert env["INPUT_EXTRA_CARGO_ARGS"] == "${{ inputs.extra-cargo-args }}"


def _python_step_env_contract() -> dict[str, str]:
    """Return the env contract for the Python coverage step."""
    steps = _generate_coverage_steps()
    python_step = next(
        step for step in steps if isinstance(step, dict) and step.get("id") == "python"
    )
    env = python_step.get("env")
    assert isinstance(env, dict)
    assert all(isinstance(key, str) for key in env)
    assert all(isinstance(value, str) for value in env.values())
    return typ.cast("dict[str, str]", env)


_COVERAGE_SENTINEL_MARKER = "coverage-sentinel.out"


@dataclasses.dataclass(frozen=True)
class _FakeUv:
    """How the fake ``uv`` behaves.

    ``venv_exit`` and ``sync_exit`` make ``uv venv`` or ``uv sync`` fail.

    When *python_log* is given, the coverage interpreter that the fake
    ``uv venv`` creates records every argument it receives on a line of its
    own, so a caller can tell one unsplit argument from several. That
    interpreter also runs ``coverage-sentinel`` by bare name. The sentinel
    exists only inside the coverage environment's scripts directory and writes
    ``_COVERAGE_SENTINEL_MARKER`` under the test's directory, so the marker's
    presence proves a real child process resolved an executable through the
    prepended directory rather than through the ambient ``PATH``.

    ``venv_python`` lets ``uv venv`` symlink a prepared coverage interpreter
    into the throwaway venv instead of installing an inert stub, so a test can
    observe the argv that ``run_python.py`` hands to the coverage tool.
    """

    venv_exit: int = 0
    sync_exit: int = 0
    python_log: Path | None = None
    venv_python: Path | None = None


def _install_python_script(fake: _FakeUv) -> str:
    """Return the shell that places the coverage interpreter in ``$venv_dir/bin``."""
    if fake.venv_python is not None:
        return f"""ln -s '{fake.venv_python}' "$venv_dir/bin/python\""""
    record_argv = (
        ""
        if fake.python_log is None
        else (
            f"printf '%s\\n' \"$@\" >> '{fake.python_log}'\n"
            "coverage-sentinel 2>/dev/null || true\n"
        )
    )
    return f"""cat > "$venv_dir/bin/python" <<'PY'
#!/usr/bin/env sh
{record_argv}exit 0
PY"""


def _sentinel_script(fake: _FakeUv, marker: Path) -> str:
    """Return the shell that installs ``coverage-sentinel``, if one is wanted."""
    if fake.python_log is None:
        return ""
    return (
        "    cat > \"$venv_dir/bin/coverage-sentinel\" <<'SENTINEL'\n"
        "#!/usr/bin/env sh\n"
        f"printf 'ran\\n' > '{marker}'\n"
        "SENTINEL\n"
        '    chmod +x "$venv_dir/bin/coverage-sentinel"\n'
    )


def _write_fake_uv(tmp_path: Path, fake: _FakeUv | None = None) -> tuple[Path, Path]:
    """Write a fake uv executable and return its bin directory and log path."""
    fake = fake or _FakeUv()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv-calls.log"
    install_python = _install_python_script(fake)
    write_sentinel = _sentinel_script(fake, tmp_path / _COVERAGE_SENTINEL_MARKER)
    uv = bin_dir / "uv"
    uv.write_text(
        f"""#!/usr/bin/env sh
printf '%s\\n' "$*" >> '{log}'
if [ "$1" = "venv" ]; then
    if [ {fake.venv_exit} -ne 0 ]; then
        echo "uv venv exploded" >&2
        exit {fake.venv_exit}
    fi
    # The venv path is the last argument, after any `--python <interpreter>`.
    for venv_dir do :; done
    mkdir -p "$venv_dir/bin"
    {install_python}
    chmod +x "$venv_dir/bin/python"
{write_sentinel}    exit 0
fi
if [ "$1" = "sync" ]; then
    if [ {fake.sync_exit} -ne 0 ]; then
        echo "uv sync exploded" >&2
        exit {fake.sync_exit}
    fi
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    return bin_dir, log


@dataclasses.dataclass(frozen=True)
class _PythonIntegrationRun:
    """Fixtures for one ``run_python.py`` integration invocation."""

    tmp_path: Path
    shell_stubs: StubManager
    bin_dir: Path
    monkeypatch: pytest.MonkeyPatch


def _python_integration_env(
    run: _PythonIntegrationRun,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return environment for run_python.py integration tests.

    Each assertion below reads the action manifest, so the integration run is
    driven through the environment names the composite step actually sets
    rather than through names invented by the test.
    """
    python_env = _python_step_env_contract()
    assert python_env["INPUT_OUTPUT_PATH"] == "${{ inputs.output-path }}"
    assert python_env["DETECTED_LANG"] == "${{ steps.detect.outputs.lang }}"
    assert python_env["DETECTED_FMT"] == "${{ steps.detect.outputs.fmt }}"
    assert python_env["BASELINE_PYTHON_FILE"] == "${{ inputs.baseline-python-file }}"
    assert python_env["INPUT_PYTEST_WORKERS"] == "${{ inputs.pytest-workers }}"
    assert python_env["INPUT_PYTHON_SOURCE"] == "${{ inputs.python-source }}"
    out = run.tmp_path / "cov.xml"
    gh = run.tmp_path / "gh.txt"
    out.write_text("<coverage lines-covered='1' lines-valid='1'/>", encoding="utf-8")
    env = {
        **run.shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "python",
        "DETECTED_FMT": "cobertura",
        "BASELINE_PYTHON_FILE": str(run.tmp_path / "baseline-python.txt"),
        "GITHUB_OUTPUT": str(gh),
        # Exercise the INPUT_PYTEST_WORKERS path explicitly; a fixed value
        # also makes the test independent of the action.yml default.
        "INPUT_PYTEST_WORKERS": "2",
        # Empty keeps uv's own discovery, whatever this repository's coverage
        # lane exported for its own run; a test that exercises the resolved
        # interpreter passes it through ``extra_env``.
        "GC_COVERAGE_PYTHON": "",
        **(extra_env or {}),
    }
    env["PATH"] = f"{run.bin_dir}{os.pathsep}{env['PATH']}"
    return env


def _run_integration_script(
    run: _PythonIntegrationRun,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Set up env, chdir, and invoke run_python.py; return (rc, stdout, stderr)."""
    env = _python_integration_env(run, extra_env)
    run.monkeypatch.chdir(run.tmp_path)
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_python.py"
    return run_script(script, env)


def _write_boundary_project(tmp_path: Path) -> Path:
    """Write a project whose test imports both local and foreign modules.

    ``femtologging`` stands in for project source and ``dependency`` for a
    third-party module reached through a sibling virtual environment, which is
    the shape ``python-source`` exists to keep out of the report.
    """
    project = tmp_path / "project"
    (project / "femtologging").mkdir(parents=True)
    (project / "femtologging" / "__init__.py").write_text(
        "def double(value: int) -> int:\n    return value * 2\n", encoding="utf-8"
    )
    foreign = (
        project / "foreign-venv" / "lib" / "python3.14" / "site-packages" / "dependency"
    )
    foreign.mkdir(parents=True)
    (foreign / "__init__.py").write_text('PACKAGE = "dependency"\n', encoding="utf-8")
    (foreign / "module.py").write_text('VALUE = "foreign"\n', encoding="utf-8")
    tests = project / "tests"
    tests.mkdir()
    (tests / "test_double.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "SITE_PACKAGES = (\n"
        "    Path(__file__).resolve().parents[1]\n"
        '    / "foreign-venv" / "lib" / "python3.14" / "site-packages"\n'
        ")\n"
        "sys.path.insert(0, str(SITE_PACKAGES))\n"
        "\n"
        "import dependency.module as foreign\n"
        "import femtologging\n"
        "\n"
        "\n"
        "def test_double() -> None:\n"
        "    assert femtologging.double(2) == 4\n"
        '    assert foreign.VALUE == "foreign"\n',
        encoding="utf-8",
    )
    return project


def _write_coverage_python(tmp_path: Path) -> tuple[Path, Path]:
    """Write a venv Python that records its argv and runs real slipcover.

    ``run_python.py`` invokes the coverage venv's Python, so a script here is
    the process boundary that observes the coverage argv while still executing
    a genuine Slipcover run. The interpreter is supplied by ``uv`` with the
    same pinned Slipcover the action installs. Returns the script and the argv
    log it appends to.

    The delegated ``uv run`` scrubs the variables this test harness leaks from
    its enclosing session before delegating. A test session started through
    ``uv run --with`` exports its overlay as ``VIRTUAL_ENV`` and exports its
    site-packages through ``PYTHONPATH``; an inherited ``PYTHONPATH`` would
    otherwise resolve pytest from the enclosing environment while Slipcover
    came from this one, mixing two site-packages in a single process. An
    inherited ``PYTEST_XDIST_WORKER`` is worse: Slipcover's pytest plugin
    treats the variable's mere presence as "this process is an xdist worker",
    so the fresh inner pytest would double-activate and abort. The real action
    runs the coverage venv's interpreter from a plain shell, so scrubbing these
    restores that isolation.
    """
    real_uv = shutil.which("uv")
    assert real_uv is not None, "the test suite requires uv on PATH"
    argv_log = tmp_path / "coverage-argv.log"
    python = tmp_path / "fake-coverage-python"
    python.write_text(
        f"""#!/usr/bin/env sh
printf '%s\\n' "$@" >> '{argv_log}'
exec env -u PYTHONPATH -u VIRTUAL_ENV \\
    -u PYTEST_XDIST_WORKER -u PYTEST_XDIST_WORKER_COUNT \\
    -u PYTEST_XDIST_TESTRUNUID \\
    '{real_uv}' run --no-project --quiet \\
    --with 'slipcover==1.1.0' --with pytest --with pytest-xdist \\
    python "$@"
""",
        encoding="utf-8",
    )
    python.chmod(0o755)
    return python, argv_log


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_threads_source_boundary_to_slipcover(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_python.py bounds the coverage report through the action's env path.

    Exercises the real Slipcover process boundary: the source input selected by
    ``INPUT_PYTHON_SOURCE`` must reach the coverage argv, and the
    report must cover project files while the foreign virtual-environment
    module stays out of it.
    """
    project = _write_boundary_project(tmp_path)
    coverage_python, argv_log = _write_coverage_python(project)
    bin_dir, _log = _write_fake_uv(project, _FakeUv(venv_python=coverage_python))
    run = _PythonIntegrationRun(project, shell_stubs, bin_dir, monkeypatch)
    env = _python_integration_env(run, {"INPUT_PYTHON_SOURCE": "femtologging"})
    out = Path(env["INPUT_OUTPUT_PATH"])
    monkeypatch.chdir(project)
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_python.py"

    returncode, stdout, stderr = run_script(script, env)

    assert returncode == 0, stderr
    argv = argv_log.read_text(encoding="utf-8").splitlines()
    assert "--source" in argv, f"slipcover argv lacks --source: {argv!r}"
    source_index = argv.index("--source")
    assert argv[source_index + 1] == "femtologging"
    filenames = [str(name) for name in etree.parse(str(out)).xpath("//class/@filename")]
    assert "femtologging/__init__.py" in filenames
    assert not [name for name in filenames if "foreign-venv" in name], (
        f"foreign site-packages leaked into the report: {filenames!r}"
    )
    assert "source scope=configured" in stdout, stdout


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
@pytest.mark.parametrize(
    "case",
    [
        (
            "/opt/py/bin/python3.13",
            "venv --python /opt/py/bin/python3.13 .venv-coverage",
        ),
        ("", "venv .venv-coverage"),
    ],
    ids=["resolved", "unresolved"],
)
def test_run_python_integration_builds_the_venv_on_the_resolved_interpreter(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str],
) -> None:
    """``main`` reads the resolved interpreter once and ``uv venv`` uses it."""
    resolved, expected_venv_call = case
    bin_dir, log = _write_fake_uv(tmp_path)

    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch),
        {"GC_COVERAGE_PYTHON": resolved},
    )

    venv_calls = [
        call
        for call in log.read_text(encoding="utf-8").splitlines()
        if call.startswith("venv ")
    ]
    assert returncode == 0
    assert venv_calls == [expected_venv_call]


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_cobertura_success(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
    snapshot: SnapshotAssertion,
) -> None:
    """run_python.py creates the venv, syncs deps, installs tooling.

    The script also writes outputs.
    """
    bin_dir, log = _write_fake_uv(tmp_path)

    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch)
    )

    uv_calls = log.read_text(encoding="utf-8").splitlines()
    venv_calls = [c for c in uv_calls if c.startswith("venv ")]
    sync_calls = [c for c in uv_calls if c.startswith("sync ")]
    pip_calls = [c for c in uv_calls if c.startswith("pip install ")]
    assert returncode == 0
    assert venv_calls, "uv venv must be called to create the coverage venv"
    assert sync_calls, "uv sync must be called to install project deps"
    assert pip_calls, "uv pip install must be called to install tooling"
    pip_args = pip_calls[0].split()
    assert "--python" in pip_args
    assert "--system" not in pip_args
    # Slipcover must carry a version floor so that an older slipcover already
    # installed by `uv sync` gets upgraded for the xdist plugin support.
    assert any(arg.startswith("slipcover>=") for arg in pip_args), (
        f"slipcover must be pinned with a version floor in {pip_args!r}"
    )
    assert "pytest" in pip_args
    assert "pytest-xdist" in pip_args
    assert "coverage" in pip_args
    gh = tmp_path / "gh.txt"
    assert gh.exists(), "GITHUB_OUTPUT file must be written"
    gh_content = gh.read_text(encoding="utf-8")
    assert gh_content.replace(tmp_path.as_posix(), "<TMP>") == snapshot(
        name="run_python_cobertura_github_output"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_uses_env_fallbacks_for_omitted_cli_args(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Omitted CLI args are resolved from GitHub Actions environment variables."""
    bin_dir, _log = _write_fake_uv(tmp_path)
    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch)
    )

    gh_content = (tmp_path / "gh.txt").read_text(encoding="utf-8").splitlines()
    assert returncode == 0
    assert f"file={tmp_path / 'cov.xml'}" in gh_content
    assert "percent=100.00" in gh_content


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_mixed_lang_path(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_python.py renames the output file for mixed-lang projects.

    The output path receives a .python infix.
    """
    bin_dir, _log = _write_fake_uv(tmp_path)
    out = tmp_path / "cov.xml"
    gh = tmp_path / "gh.txt"
    out.write_text("<coverage lines-covered='1' lines-valid='1'/>", encoding="utf-8")
    env = {
        **shell_stubs.env,
        "INPUT_OUTPUT_PATH": str(out),
        "DETECTED_LANG": "mixed",
        "DETECTED_FMT": "cobertura",
        "BASELINE_PYTHON_FILE": "",
        "GITHUB_OUTPUT": str(gh),
        "GC_COVERAGE_PYTHON": "",
    }
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    monkeypatch.chdir(tmp_path)
    # Provide the expected renamed file so coverage parser can read it
    mixed_out = tmp_path / "cov.python.xml"
    mixed_out.write_text(
        "<coverage lines-covered='1' lines-valid='1'/>", encoding="utf-8"
    )
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_python.py"
    returncode, _stdout, _stderr = run_script(script, env)

    assert returncode == 0
    gh_content = gh.read_text(encoding="utf-8")
    assert "cov.python.xml" in gh_content, (
        "mixed-lang output path must include .python infix"
    )


@dataclasses.dataclass(frozen=True)
class UvFailureSpec:
    """Pairs a fake-uv exit-code configuration with the expected stderr fragment."""

    fake: _FakeUv
    expected_in_stderr: str | None


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
@pytest.mark.parametrize(
    "spec",
    [
        UvFailureSpec(fake=_FakeUv(venv_exit=1), expected_in_stderr="uv venv exploded"),
        UvFailureSpec(fake=_FakeUv(sync_exit=2), expected_in_stderr="uv sync failed"),
    ],
    ids=["uv-venv-fails", "uv-sync-fails"],
)
def test_run_python_integration_uv_failure_modes(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
    spec: UvFailureSpec,
) -> None:
    """run_python.py exits non-zero and shows why when uv venv or uv sync fails.

    The venv case asserts uv's own message, not merely the wrapper's prefix:
    a warm cache restore once made ``uv venv`` exit 2 and the job log showed
    only the status, because the stderr was captured and dropped (#547).
    """
    bin_dir, _log = _write_fake_uv(tmp_path, spec.fake)

    returncode, _stdout, stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch)
    )

    assert returncode != 0
    if spec.expected_in_stderr is not None:
        assert spec.expected_in_stderr in stderr


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_venv_python_symlink_targets_venv(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uv receives the venv symlink path, not the resolved system Python."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv-calls.log"
    system_python = tmp_path / "usr" / "bin" / "python3.12"
    uv = bin_dir / "uv"
    uv.write_text(
        f"""#!/usr/bin/env sh
printf '%s\\n' "$*" >> '{log}'
if [ "$1" = "venv" ]; then
    mkdir -p "$2/bin" '{system_python.parent}'
    cat > '{system_python}' <<'PY'
#!/usr/bin/env sh
exit 0
PY
    chmod +x '{system_python}'
    ln -s '{system_python}' "$2/bin/python"
    exit 0
fi
exit 0
""",
        encoding="utf-8",
    )
    uv.chmod(0o755)

    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch)
    )

    uv_calls = log.read_text(encoding="utf-8").splitlines()
    sync_calls = [c for c in uv_calls if c.startswith("sync ")]
    pip_calls = [c for c in uv_calls if c.startswith("pip install ")]
    assert returncode == 0
    assert sync_calls, "uv sync must be called to install project deps"
    assert pip_calls, "uv pip install must be called to install tooling"
    expected_python = (tmp_path / ".venv-coverage" / "bin" / "python").absolute()
    resolved_python = system_python.resolve()

    sync_args = sync_calls[0].split()
    pip_args = pip_calls[0].split()
    sync_python = sync_args[sync_args.index("--python") + 1]
    pip_python = pip_args[pip_args.index("--python") + 1]

    assert sync_python == str(expected_python)
    assert pip_python == str(expected_python)
    assert sync_python != str(resolved_python)
    assert pip_python != str(resolved_python)


def _python_source_input() -> dict[str, object]:
    """Return the ``python-source`` declaration from the action manifest."""
    inputs = _generate_coverage_action().get("inputs")
    assert isinstance(inputs, dict)
    assert "python-source" in inputs, (
        "the action must declare python-source; an undeclared input is "
        "ignored with a warning rather than failing the step"
    )
    declaration = inputs["python-source"]
    assert isinstance(declaration, dict)
    return typ.cast("dict[str, object]", declaration)


def test_action_declares_python_source_as_optional_and_empty_by_default() -> None:
    """The manifest keeps the new input optional and empty for every caller."""
    declaration = _python_source_input()
    assert declaration.get("required") is False
    assert declaration.get("default") == ""


def test_action_maps_python_source_onto_the_coverage_step_environment() -> None:
    """The Python coverage step reads the input under its documented name."""
    assert _python_step_env_contract()["INPUT_PYTHON_SOURCE"] == (
        "${{ inputs.python-source }}"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
@pytest.mark.parametrize("python_source", ["episodic,alembic", "./lading"])
def test_run_python_integration_passes_one_unsplit_source_argument(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
    python_source: str,
) -> None:
    """The declared action input reaches Slipcover as one value before branching.

    The coverage interpreter records one argument per line, so a scope split on
    its commas would appear as several lines rather than one.
    """
    argv_log = tmp_path / "coverage-python-argv.log"
    bin_dir, _log = _write_fake_uv(tmp_path, _FakeUv(python_log=argv_log))

    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch),
        {"INPUT_PYTHON_SOURCE": python_source},
    )

    assert returncode == 0
    argv = argv_log.read_text(encoding="utf-8").splitlines()
    assert "--source" in argv, f"slipcover argv lacks a source scope: {argv!r}"
    index = argv.index("--source")
    assert argv[index + 1 : index + 3] == [python_source, "--branch"]


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_omits_source_when_the_input_is_unset(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset input leaves the Slipcover argv as it was before the scope."""
    argv_log = tmp_path / "coverage-python-argv.log"
    bin_dir, _log = _write_fake_uv(tmp_path, _FakeUv(python_log=argv_log))

    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch),
        {"INPUT_PYTHON_SOURCE": ""},
    )

    assert returncode == 0
    argv = argv_log.read_text(encoding="utf-8").splitlines()
    assert "--source" not in argv, f"unscoped run must not pass a source: {argv!r}"
    assert argv[:3] == ["-m", "slipcover", "--branch"]


@pytest.mark.skipif(sys.platform == "win32", reason="fake uv helper emits POSIX sh")
def test_run_python_integration_child_resolves_through_the_coverage_environment(
    tmp_path: Path,
    shell_stubs: StubManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child launched by the coverage process finds the environment's tools.

    The sentinel executable exists only in the coverage environment's scripts
    directory, and the coverage interpreter runs it by bare name, so the marker
    it writes can only appear if that directory reached the child's ``PATH``.
    """
    argv_log = tmp_path / "coverage-python-argv.log"
    bin_dir, _log = _write_fake_uv(tmp_path, _FakeUv(python_log=argv_log))
    sentinel = tmp_path / ".venv-coverage" / "bin" / "coverage-sentinel"
    marker = tmp_path / _COVERAGE_SENTINEL_MARKER

    returncode, _stdout, _stderr = _run_integration_script(
        _PythonIntegrationRun(tmp_path, shell_stubs, bin_dir, monkeypatch)
    )

    assert returncode == 0
    assert sentinel.exists(), "the sentinel must live only in the coverage venv"
    assert not (bin_dir / "coverage-sentinel").exists(), (
        "an ambient copy would make the marker prove nothing"
    )
    assert marker.exists(), (
        "the coverage interpreter's child could not resolve an executable from "
        "the coverage environment's scripts directory"
    )
