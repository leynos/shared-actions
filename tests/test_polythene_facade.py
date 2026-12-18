"""Directly test the packaging Polythene facade's dependency contract.

The facade binds tool, refresh and execution callbacks explicitly, then
delegates rootfs process/error/lifetime handling to
``test_support.polythene_support``. Action-local packaging rootfs tests exercise
that composition through the action compatibility surface; these cases target
the facade contract itself.
"""

from __future__ import annotations

import contextlib
import subprocess
import typing as typ
from pathlib import Path

import pytest
from plumbum.commands.processes import ProcessExecutionError

from test_support import polythene_support
from test_support.polythene_facade import _Dependencies, make_polythene_facade
from test_support.polythene_support import IsolationUnavailableError

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def test_command_and_execute_build_the_expected_argv() -> None:
    """Both public operations delegate through this facade's tool runner."""
    invocations: list[tuple[str, ...]] = []

    def run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
        """Record argv and return a stable command result."""
        invocations.append(tuple(str(argument) for argument in arguments))
        return "captured"

    facade = make_polythene_facade(
        _Dependencies(
            run_tool_command=run_tool_command,
            refresh_registry_image=lambda _image: None,
        )
    )

    assert facade.command(("polythene", "--quiet"), "version") == "captured", (
        "The command wrapper must return the runner's output"
    )
    assert (
        facade.execute(("polythene",), "uid", "/store", "echo", "hello world")
        == "captured"
    ), "The execute wrapper must return the runner's output"
    assert invocations == [
        ("uv", "run", "polythene", "--quiet", "version"),
        (
            "uv",
            "run",
            "polythene",
            "exec",
            "uid",
            "--store",
            "/store",
            "--",
            "echo",
            "hello world",
        ),
    ], "Facade operations must preserve argument boundaries and ordering"


def test_rootfs_refreshes_pulls_probes_and_owns_the_handle_lifetime() -> None:
    """A rootfs handle uses the live store and its facade's captured callbacks."""
    events: list[tuple[str, ...]] = []
    store_paths: list[Path] = []

    def run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
        """Record argv and return a pull UID or command output."""
        argv = tuple(str(argument) for argument in arguments)
        events.append(argv)
        if argv[3] == "pull":
            store_paths.append(Path(argv[-1]))
            return "root-uid\n"
        return "executed"

    def refresh_registry_image(image: str) -> None:
        """Record the requested registry refresh before the rootfs pull."""
        events.append(("podman", "pull", image))

    facade = make_polythene_facade(
        _Dependencies(run_tool_command, refresh_registry_image)
    )
    image = "docker.io/library/alpine:latest"

    with facade.rootfs(("polythene",), image, refresh_registry_image=True) as rootfs:
        store = rootfs.store
        assert store.is_dir(), "The temporary store must live inside the context"
        assert rootfs.uid == "root-uid", "The handle must retain the pulled UID"
        assert rootfs.root == store / "root-uid", "The root must use this store"
        assert rootfs.exec("printf", "hello world") == "executed", (
            "The handle must use the captured execution operation"
        )

    assert not store.exists(), "The facade must release the store on context exit"
    assert events[0] == ("podman", "pull", image), (
        "Registry refresh must happen before export"
    )
    pull, probe, handle_exec = events[1:]
    assert pull[:5] == ("uv", "run", "polythene", "pull", image), (
        "The pull must use the selected executable and image"
    )
    assert pull[5:7] == ("--store", str(store)), (
        "The pull must use the context-owned store"
    )
    assert probe == (
        "uv",
        "run",
        "polythene",
        "exec",
        "root-uid",
        "--store",
        str(store),
        "--",
        "true",
    ), "Rootfs creation must probe the pulled image and store"
    assert handle_exec == (
        "uv",
        "run",
        "polythene",
        "exec",
        "root-uid",
        "--store",
        store.as_posix(),
        "--",
        "printf",
        "hello world",
    ), "A yielded handle must use the operations captured by its facade"
    assert store_paths == [store], "Pull must receive the context-owned store"


def _assert_process_failure_cause(
    wrapped: BaseException | None,
    failure: subprocess.CalledProcessError,
    failure_at: str,
) -> None:
    """Assert the cause shape for refresh versus command-runner failures."""
    if failure_at == "refresh":
        assert wrapped is failure, "Refresh failures must retain their cause"
    else:
        assert isinstance(wrapped, ProcessExecutionError), (
            "Runner failures must retain Polythene's process-error boundary"
        )
        assert wrapped.__cause__ is failure, (
            "The original process failure must be chained"
        )


def _failure_callbacks(
    failure_at: str,
    failure: subprocess.CalledProcessError,
    events: list[str],
) -> _Dependencies:
    """Build rootfs callbacks that fail at the requested preparation stage."""

    def run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
        """Fail at the selected export step and model successful others."""
        operation = str(arguments[3])
        events.append(operation)
        if operation == {"pull": "pull", "probe": "exec"}.get(failure_at):
            raise failure
        return "root-uid\n"

    def refresh_registry_image(_image: str) -> None:
        """Fail refresh when selected and otherwise record its invocation."""
        events.append("refresh")
        if failure_at == "refresh":
            raise failure

    return _Dependencies(run_tool_command, refresh_registry_image)


@pytest.mark.parametrize("failure_at", ["refresh", "pull", "probe"])
def test_rootfs_wraps_process_errors_and_releases_the_store(
    failure_at: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refresh, export and probe process failures retain the shared boundary.

    Parameters
    ----------
    failure_at : str
        Rootfs operation that raises the child-process error.
    tmp_path : Path
        Parent for the injected temporary store.
    monkeypatch : pytest.MonkeyPatch
        Replaces the store factory within the scoped support module.
    """
    store = tmp_path / failure_at
    failure = subprocess.CalledProcessError(17, ["polythene"])
    events: list[str] = []
    dependencies = _failure_callbacks(failure_at, failure, events)

    @contextlib.contextmanager
    def temporary_store() -> typ.Iterator[str]:
        """Create and clean an owned directory for this failure probe."""
        store.mkdir()
        try:
            yield str(store)
        finally:
            store.rmdir()

    monkeypatch.setattr(
        polythene_support.tempfile, "TemporaryDirectory", temporary_store
    )
    facade = make_polythene_facade(dependencies)

    with (
        pytest.raises(IsolationUnavailableError) as raised,
        facade.rootfs(("polythene",), "example:latest", refresh_registry_image=True),
    ):
        pytest.fail("A failed preparation operation must not yield a handle")

    _assert_process_failure_cause(raised.value.__cause__, failure, failure_at)
    assert not store.exists(), "Failed preparation must still release its store"
    expected_events = {
        "refresh": ["refresh"],
        "pull": ["refresh", "pull"],
        "probe": ["refresh", "pull", "exec"],
    }
    assert events == expected_events[failure_at], (
        "Rootfs preparation must stop at the selected failed operation"
    )


def test_empty_pull_uid_is_rejected_before_probe() -> None:
    """A pull without an identifier never produces an apparently valid handle."""
    invocations: list[tuple[str, ...]] = []

    def run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
        """Record the empty pull result and any unexpected later command."""
        invocations.append(tuple(str(argument) for argument in arguments))
        return "\n" if arguments[3] == "pull" else "unexpected"

    facade = make_polythene_facade(_Dependencies(run_tool_command, lambda _image: None))

    with (
        pytest.raises(IsolationUnavailableError, match="empty uid"),
        facade.rootfs(("polythene",), "example:latest"),
    ):
        pytest.fail("An empty pull UID must not be yielded")

    assert len(invocations) == 1, "The pull should be the only invocation"
    assert invocations[0][3] == "pull", "An empty UID must stop before probing"


def test_handles_keep_callbacks_from_their_own_facades(tmp_path: Path) -> None:
    """Creating another facade cannot replace an existing handle's callback.

    Parameters
    ----------
    tmp_path : Path
        Parent path used to give the two handles distinct stores.
    """
    first_calls: list[tuple[str, ...]] = []
    second_calls: list[tuple[str, ...]] = []

    def runner(
        calls: list[tuple[str, ...]], result: str
    ) -> cabc.Callable[[cabc.Sequence[str | Path]], str]:
        """Build a command runner tied to one callback's observation list."""

        def run_tool_command(arguments: cabc.Sequence[str | Path]) -> str:
            """Record argv in the owning facade and return its result."""
            calls.append(tuple(str(argument) for argument in arguments))
            return result

        return run_tool_command

    first = make_polythene_facade(
        _Dependencies(runner(first_calls, "first"), lambda _image: None)
    )
    first_handle = first.rootfs_type(
        command=("polythene",), uid="first-uid", store=tmp_path / "first"
    )
    second = make_polythene_facade(
        _Dependencies(runner(second_calls, "second"), lambda _image: None)
    )
    second_handle = second.rootfs_type(
        command=("polythene",), uid="second-uid", store=tmp_path / "second"
    )

    assert first_handle.exec("true") == "first", (
        "The first handle must use its own facade's runner"
    )
    assert second_handle.exec("true") == "second", (
        "The second handle must use its own facade's runner"
    )
    assert first_calls == [
        (
            "uv",
            "run",
            "polythene",
            "exec",
            "first-uid",
            "--store",
            (tmp_path / "first").as_posix(),
            "--",
            "true",
        )
    ], "The first handle must preserve its UID, store and command arguments"
    assert second_calls == [
        (
            "uv",
            "run",
            "polythene",
            "exec",
            "second-uid",
            "--store",
            (tmp_path / "second").as_posix(),
            "--",
            "true",
        )
    ], "The second handle must preserve its UID, store and command arguments"
