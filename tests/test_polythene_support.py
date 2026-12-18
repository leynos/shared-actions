"""Check Polythene command, availability and temporary-rootfs contracts."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest
from plumbum.commands.processes import ProcessExecutionError, ProcessTimedOut

from test_support.polythene_support import (
    IsolationUnavailableError,
    PodmanProbeState,
    PolytheneOperations,
    probe_podman,
    rootfs_scope,
    run_polythene,
)


@pytest.mark.parametrize(
    ("output", "expected"),
    [("uid-42\n", "uid-42"), ("notice\nuid-42\n", "uid-42")],
    ids=["uid-line", "last-line-is-uid"],
)
def test_rootfs_yields_uid_and_live_store(output: str, expected: str) -> None:
    """The returned UID and store remain usable during the context.

    Parameters
    ----------
    output : str
        Pull output containing the selected image UID.
    expected : str
        UID expected from the final output line.
    """
    command = mock.Mock(return_value=output)
    execute = mock.Mock(return_value="")
    refresh = mock.Mock()
    operations = PolytheneOperations(command=command, execute=execute, refresh=refresh)
    store_path: Path | None = None

    with rootfs_scope(
        ("polythene",),
        "image:tag",
        refresh_registry_image=False,
        operations=operations,
    ) as (uid, store):
        store_path = store
        assert uid == expected, "The final pull output line must select the UID"
        assert store.is_dir(), "The temporary rootfs store must live within the context"

    assert store_path is not None, "The scope must return the allocated store path"
    assert not store_path.exists(), (
        "The temporary rootfs store must be removed after exit"
    )
    command.assert_called_once_with(
        ("polythene",), "pull", "image:tag", "--store", str(store_path)
    )
    refresh.assert_not_called()
    execute.assert_called_once_with(("polythene",), expected, str(store_path), "true")


@pytest.mark.parametrize(
    "output", ["", "\n", " \t \n"], ids=["empty", "newline", "whitespace"]
)
def test_empty_pull_uid_has_typed_isolation_failure_and_cleans_store(
    output: str,
) -> None:
    """Empty pull output raises the documented error and removes its store.

    Parameters
    ----------
    output : str
        Empty or whitespace-only pull output without a usable UID.
    """
    execute = mock.Mock(return_value="")
    refresh = mock.Mock()
    stores: list[Path] = []

    def record_store(command: tuple[str, ...], *args: str) -> str:
        """Capture the temporary store argument for cleanup verification."""
        stores.append(Path(args[-1]))
        return output

    operations = PolytheneOperations(record_store, execute, refresh)
    with (
        pytest.raises(IsolationUnavailableError) as raised,
        rootfs_scope(
            ("polythene",),
            "image:tag",
            refresh_registry_image=False,
            operations=operations,
        ),
    ):
        pytest.fail("A pull without a UID must not yield a rootfs")
    assert str(raised.value) == IsolationUnavailableError.EMPTY_UID_MESSAGE, (
        "Missing pull UID must use the stable isolation diagnostic"
    )
    assert len(stores) == 1, "One temporary store must be allocated for the pull"
    assert not stores[0].exists(), "Failed rootfs setup must clean its temporary store"
    execute.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        ProcessExecutionError(("polythene",), 1, "failed", "pull failed"),
        subprocess.CalledProcessError(1, ["polythene"], stderr="pull failed"),
    ],
    ids=["plumbum-process-error", "subprocess-error"],
)
def test_pull_failures_become_isolation_errors(failure: Exception) -> None:
    """Process failures from the pull callback retain cause and diagnostic.

    Parameters
    ----------
    failure : Exception
        Supported process failure raised by the pull callback.
    """
    command = mock.Mock(side_effect=failure)
    execute = mock.Mock(return_value="")
    refresh = mock.Mock()
    operations = PolytheneOperations(command=command, execute=execute, refresh=refresh)
    with (
        pytest.raises(IsolationUnavailableError) as raised,
        rootfs_scope(
            ("polythene",),
            "image:tag",
            refresh_registry_image=False,
            operations=operations,
        ),
    ):
        pytest.fail("A failed pull must not yield a rootfs")
    assert str(raised.value) == str(failure), (
        "The wrapped pull failure must retain the complete original diagnostic"
    )
    assert raised.value.__cause__ is failure, (
        "The original pull failure must remain the cause"
    )


@pytest.mark.parametrize(
    "failure",
    [
        ProcessExecutionError(("polythene",), 1, "failed", "exec failed"),
        subprocess.CalledProcessError(1, ["polythene"], stderr="exec failed"),
    ],
    ids=["plumbum-process-error", "subprocess-error"],
)
def test_rootfs_execution_failure_becomes_isolation_error(failure: Exception) -> None:
    """Failure to run true inside the pulled rootfs prevents yielding it.

    Parameters
    ----------
    failure : Exception
        Supported process failure raised by the rootfs execution callback.
    """
    stores: list[Path] = []

    def pull(_command: tuple[str, ...], *args: str) -> str:
        """Record the store and return a valid image UID."""
        stores.append(Path(args[-1]))
        return "uid-42"

    execute = mock.Mock(side_effect=failure)
    operations = PolytheneOperations(
        command=pull,
        execute=execute,
        refresh=mock.Mock(),
    )
    with (
        pytest.raises(IsolationUnavailableError) as raised,
        rootfs_scope(
            ("polythene",),
            "image:tag",
            refresh_registry_image=False,
            operations=operations,
        ),
    ):
        pytest.fail("A rootfs that cannot execute true must not be yielded")
    assert str(raised.value) == str(failure), (
        "The wrapped execution failure must retain the complete original diagnostic"
    )
    assert raised.value.__cause__ is failure, (
        "The execution failure must remain the cause"
    )
    assert len(stores) == 1, "The failed execution must have used the pulled rootfs"
    assert not stores[0].exists(), "Failed rootfs validation must clean its store"


def test_rootfs_refreshes_before_pull() -> None:
    """Requested image refresh completes before the rootfs pull."""
    events: list[str] = []
    stores: list[Path] = []

    def pull(_polythene: tuple[str, ...], *args: str) -> str:
        """Capture the live store path passed to the pull callback."""
        store_path = Path(args[-1])
        stores.append(store_path)
        assert store_path.is_dir(), "The pull callback must receive a live store"
        events.append("pull")
        return "uid"

    command = mock.Mock(side_effect=pull)
    execute = mock.Mock(return_value="")
    refresh = mock.Mock(side_effect=lambda _image: events.append("refresh"))
    operations = PolytheneOperations(command=command, execute=execute, refresh=refresh)
    with rootfs_scope(
        ("polythene",),
        "image:tag",
        refresh_registry_image=True,
        operations=operations,
    ):
        assert events == ["refresh", "pull"], "Image refresh must precede the pull"
    refresh.assert_called_once_with("image:tag")
    command.assert_called_once()
    assert command.call_args.args[:2] == (("polythene",), "pull"), (
        "The pull callback must receive the command tuple and pull operation"
    )
    assert command.call_args.args[2:4] == ("image:tag", "--store"), (
        "The pull callback must receive the requested image and store option"
    )
    assert len(stores) == 1, "The pull callback must receive one temporary store"
    assert not stores[0].exists(), (
        "The temporary rootfs store must be removed after scope exit"
    )


def test_podman_absence_skips_the_probe() -> None:
    """Missing Podman executable returns unavailable without invoking the probe."""
    probe = mock.Mock()
    result = probe_podman(executable=None, probe=probe)
    assert result.available is False, "Absent Podman must report unavailable"
    probe.assert_not_called()
    assert result.state is PodmanProbeState.ABSENT, "Absence must be explicit"
    assert result.exit_code is None, "No probe means no exit status"
    assert result.cause is None, "No probe means no failure cause"
    assert result.diagnostic == "Podman executable is absent", (
        "Optional-runtime skips must explain an absent executable"
    )


@pytest.mark.parametrize(
    ("result", "expected"),
    [(0, True), (1, False), (125, False)],
    ids=["available", "failure", "runtime-error"],
)
def test_podman_probe_uses_its_exit_status(result: int, *, expected: bool) -> None:
    """Only a successful probe marks the executable available.

    Parameters
    ----------
    result : int
        Exit status returned by the probe callback.
    expected : bool
        Availability corresponding to the zero-status rule.
    """
    probe = mock.Mock(return_value=result)
    outcome = probe_podman(executable="/bin/podman", probe=probe)
    assert outcome.available is expected, (
        "Podman availability must follow the probe status"
    )
    probe.assert_called_once_with("/bin/podman")
    state = PodmanProbeState.AVAILABLE if expected else PodmanProbeState.NONZERO
    assert outcome.state is state, "Successful and nonzero probes must differ"
    assert outcome.exit_code == result, "Retain the exact probe exit status"
    assert outcome.cause is None, "A returned status has no exception cause"
    diagnostic = (
        "Podman runtime is available"
        if expected
        else f"Podman probe returned exit status {result}"
    )
    assert outcome.diagnostic == diagnostic, "Skip diagnostics must retain status"


@pytest.mark.parametrize(
    "failure",
    [
        OSError("missing library"),
        ProcessExecutionError(("podman",), 1, "", "cannot connect"),
        ProcessTimedOut("probe timed out", ["podman"]),
    ],
    ids=["os-error", "process-error", "timeout"],
)
def test_podman_probe_failures_preserve_their_cause(failure: Exception) -> None:
    """Expected runtime errors do not escape the optional Podman probe.

    Parameters
    ----------
    failure : Exception
        Supported operating-system or Plumbum probe error.
    """
    probe = mock.Mock(side_effect=failure)
    result = probe_podman(executable="/bin/podman", probe=probe)
    assert result.available is False, (
        "Expected Podman probe failures must report unavailable"
    )
    assert result.state is PodmanProbeState.FAILED, "Probe failures must stay explicit"
    assert result.cause is failure, "Preserve the exact original failure object"
    assert result.exit_code is None, "A failed callback returned no exit status"
    assert type(failure).__name__ in result.diagnostic, (
        "The skip boundary must distinguish OS, process and timeout failures"
    )
    assert str(failure) in result.diagnostic, "Retain the underlying failure diagnostic"
    probe.assert_called_once_with("/bin/podman")


def test_unexpected_podman_probe_failures_propagate() -> None:
    """Callback programming errors remain visible at the collection boundary."""
    failure = ValueError("invalid probe configuration")
    with pytest.raises(ValueError, match="invalid probe configuration") as raised:
        probe_podman(executable="/bin/podman", probe=mock.Mock(side_effect=failure))
    assert raised.value is failure, "Unexpected probe errors must propagate unchanged"


def test_run_polythene_passes_one_complete_command() -> None:
    """The callback receives uv, the Polythene tuple and all child arguments."""
    runner = mock.Mock(return_value="version 1")
    result = run_polythene(
        ("polythene", "--offline"),
        ("--version",),
        run_command=runner,
    )
    assert result == "version 1", "Child stdout must be returned to the caller"
    runner.assert_called_once_with(["uv", "run", "polythene", "--offline", "--version"])


def test_run_polythene_converts_called_process_error() -> None:
    """The facade runner's process error is wrapped in Plumbum's error type."""
    failure = subprocess.CalledProcessError(
        9, ["uv", "run", "polythene"], output="stdout", stderr="stderr"
    )
    runner = mock.Mock(side_effect=failure)
    with pytest.raises(ProcessExecutionError) as raised:
        run_polythene(("polythene",), ("pull",), run_command=runner)
    assert raised.value.retcode == 9, "The converted error must retain its exit status"
    assert raised.value.stdout == "stdout", "The converted error must retain stdout"
    assert raised.value.stderr == "stderr", "The converted error must retain stderr"
    assert raised.value.__cause__ is failure, (
        "The converted error must retain its cause"
    )
