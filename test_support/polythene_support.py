"""Run Polythene commands and manage isolated rootfs lifetimes.

This support module owns the command execution, runtime probe and rootfs
context operations used by ``polythene_facade.make_polythene_facade``. The
facade supplies caller-owned command, execution and refresh callbacks while
this module applies the shared error boundary and temporary-store lifecycle.
The focused unit tests in ``tests/test_polythene_support.py`` exercise command
and probe errors. ``tests/test_polythene_store.py`` checks injected store
creation, cleanup and exception propagation. The packaging action retains its
historical module-level API through ``_packaging_utils`` and the facade.
"""

from __future__ import annotations

import contextlib
import dataclasses as dc
import enum
import subprocess
import tempfile
import typing as typ
from pathlib import Path

from plumbum.commands.processes import ProcessExecutionError, ProcessTimedOut

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class IsolationUnavailableError(RuntimeError):
    """Report that the Polythene rootfs could not provide isolation.

    Attributes
    ----------
    EMPTY_UID_MESSAGE : str
        Diagnostic used when a pull command returns no usable UID.
    """

    EMPTY_UID_MESSAGE = "polythene pull returned empty uid"


@dc.dataclass(frozen=True)
class PolytheneOperations:
    """Bundle callbacks used to pull and execute inside a Polythene rootfs.

    Parameters
    ----------
    command : Callable[..., str]
        Called as ``command(polythene, *args)`` and returns standard output.
    execute : Callable[..., str]
        Called as ``execute(polythene, uid, store, *cmd)`` and returns output.
    refresh : Callable[[str], None]
        Called as ``refresh(image)`` before pulling a registry image.
    temporary_directory_factory : Callable[[], ContextManager[str]], optional
        Own the temporary store and remove it on exit. When omitted, the scope
        uses ``tempfile.TemporaryDirectory``.

    Attributes
    ----------
    command : Callable[..., str]
        Callback for ``command(polythene, *args)``.
    execute : Callable[..., str]
        Callback for ``execute(polythene, uid, store, *cmd)``.
    refresh : Callable[[str], None]
        Callback for ``refresh(image)`` when image refresh is requested.
    temporary_directory_factory : Callable[[], ContextManager[str]] or None
        Optional store factory resolved lazily when the scope is entered.

    Notes
    -----
    ``rootfs_scope`` converts ``ProcessExecutionError`` and
    ``subprocess.CalledProcessError`` from refresh, pull or execution into
    ``IsolationUnavailableError``. Other exceptions, including timeout
    exceptions, propagate.
    """

    command: cabc.Callable[..., str]
    execute: cabc.Callable[..., str]
    refresh: cabc.Callable[[str], None]
    temporary_directory_factory: (
        cabc.Callable[[], contextlib.AbstractContextManager[str]] | None
    ) = None


def run_polythene(
    polythene: tuple[str, ...],
    args: tuple[str, ...],
    *,
    run_command: cabc.Callable[[cabc.Sequence[str | Path]], str],
) -> str:
    """Run Polythene through the supplied child-command adapter.

    Parameters
    ----------
    polythene : tuple[str, ...]
        Executable and fixed Polythene options.
    args : tuple[str, ...]
        Arguments appended after ``uv run`` and the Polythene command.
    run_command : Callable[[Sequence[str | Path]], str]
        Execute the complete argument sequence and return standard output.

    Returns
    -------
    str
        Standard output from the child command.

    Raises
    ------
    ProcessExecutionError
        If ``run_command`` raises ``subprocess.CalledProcessError``. The
        original exception is retained as the cause. Other exceptions
        propagate unchanged.

    Examples
    --------
    ``run_polythene(("polythene",), ("--version",), run_command=runner)``
    passes ``["uv", "run", "polythene", "--version"]`` to ``runner``.
    """
    try:
        return run_command(["uv", "run", *polythene, *args])
    except subprocess.CalledProcessError as exc:
        raise ProcessExecutionError(
            exc.cmd, exc.returncode, exc.output, exc.stderr
        ) from exc


@contextlib.contextmanager
def rootfs_scope(
    polythene: tuple[str, ...],
    image: str,
    *,
    refresh_registry_image: bool,
    operations: PolytheneOperations,
) -> typ.Iterator[tuple[str, Path]]:
    """Pull and own a rootfs for the duration of isolated child commands.

    Parameters
    ----------
    polythene : tuple[str, ...]
        Polythene command and fixed options.
    image : str
        Image to pull and check.
    refresh_registry_image : bool
        Refresh the registry image before pulling when true.
    operations : PolytheneOperations
        Callbacks with positional inputs ``command(polythene, *args)``,
        ``execute(polythene, uid, store, *cmd)`` and ``refresh(image)``.
        Its optional store factory defaults to ``tempfile.TemporaryDirectory``.

    Yields
    ------
    tuple[str, Path]
        The pulled UID and temporary store path. Both are valid only inside
        the context; the exported rootfs store is removed on exit.

    Raises
    ------
    IsolationUnavailableError
        If pull output has no UID, or a pull/execution callback raises
        ``ProcessExecutionError`` or ``subprocess.CalledProcessError``. Wrapped
        process failures from refresh, pull and execution retain their message
        and cause. Other exceptions, including timeout exceptions, propagate.

    Examples
    --------
    .. code-block:: python

       with rootfs_scope(
           polythene, image, refresh_registry_image=False, operations=ops
       ) as (uid, store):
           operations.execute(polythene, uid, str(store), "some-command")

    """
    store_factory = operations.temporary_directory_factory
    if store_factory is None:
        store_factory = tempfile.TemporaryDirectory
    with store_factory() as store:
        try:
            if refresh_registry_image:
                operations.refresh(image)
            uid = _pull_and_probe_rootfs(polythene, image, store, operations)
        except (
            ProcessExecutionError,
            subprocess.CalledProcessError,
        ) as exc:
            raise IsolationUnavailableError(str(exc)) from exc
        yield uid, Path(store)


def _pull_and_probe_rootfs(
    polythene: tuple[str, ...],
    image: str,
    store: str,
    operations: PolytheneOperations,
) -> str:
    """Pull a usable UID and verify execution inside its live store."""
    pull_output = operations.command(polythene, "pull", image, "--store", store)
    uid_lines = pull_output.splitlines()
    uid = uid_lines[-1].strip() if uid_lines else ""
    if not uid:
        raise IsolationUnavailableError(IsolationUnavailableError.EMPTY_UID_MESSAGE)
    operations.execute(polythene, uid, store, "true")
    return uid


class PodmanProbeState(enum.Enum):
    """Distinguish executable discovery, runtime status and probe failure.

    Attributes
    ----------
    ABSENT
        No executable was discovered, so no probe ran.
    AVAILABLE
        The executable answered the probe with status zero.
    NONZERO
        The probe ran and returned a nonzero exit status.
    FAILED
        The probe raised a supported operating-system or process exception.
    """

    ABSENT = "absent"
    AVAILABLE = "available"
    NONZERO = "nonzero"
    FAILED = "failed"


@dc.dataclass(frozen=True, slots=True)
class PodmanProbeResult:
    """Retain the outcome and failure evidence of one optional runtime probe.

    Parameters
    ----------
    state : PodmanProbeState
        Executable absence, successful probe, nonzero status or probe failure.
    exit_code : int or None, optional
        Exact probe status when execution returned normally.
    cause : OSError, ProcessExecutionError, ProcessTimedOut or None, optional
        Original exception when the probe failed before returning a status.
    """

    state: PodmanProbeState
    exit_code: int | None = None
    cause: OSError | ProcessExecutionError | ProcessTimedOut | None = None

    @property
    def available(self) -> bool:
        """Report successful availability for optional-runtime decisions.

        Returns
        -------
        bool
            True only for a completed zero-status probe.
        """
        return self.state is PodmanProbeState.AVAILABLE

    @property
    def diagnostic(self) -> str:
        """Describe the retained outcome for a test-boundary skip reason.

        Returns
        -------
        str
            Executable absence, success, exit status, or exception type and text.
        """
        if self.cause is not None:
            return f"Podman probe failed with {type(self.cause).__name__}: {self.cause}"
        if self.state is PodmanProbeState.NONZERO:
            return f"Podman probe returned exit status {self.exit_code}"
        if self.state is PodmanProbeState.ABSENT:
            return "Podman executable is absent"
        if self.state is PodmanProbeState.AVAILABLE:
            return "Podman runtime is available"
        return "Podman probe failed"


def probe_podman(
    *, executable: str | None, probe: cabc.Callable[[str], int]
) -> PodmanProbeResult:
    """Probe an optional Podman runtime while retaining every failure category.

    Parameters
    ----------
    executable : str or None
        Resolved executable path. Absence returns without running the probe.
    probe : Callable[[str], int]
        External availability check returning its integer exit status.

    Returns
    -------
    PodmanProbeResult
        ABSENT without a probe, AVAILABLE for status zero, NONZERO with its
        exit status, or FAILED carrying the original OSError,
        ProcessExecutionError or ProcessTimedOut.

    Raises
    ------
    Exception
        Other exceptions from the callback propagate to the caller.

    Examples
    --------
    ``probe_podman(executable=None, probe=check).state`` is ABSENT and ``check``
    never runs. A returned status of 125 produces NONZERO with exit_code 125.
    """
    if executable is None:
        return PodmanProbeResult(PodmanProbeState.ABSENT)
    try:
        status = probe(executable)
    except (OSError, ProcessExecutionError, ProcessTimedOut) as exc:
        return PodmanProbeResult(PodmanProbeState.FAILED, cause=exc)
    state = PodmanProbeState.AVAILABLE if status == 0 else PodmanProbeState.NONZERO
    return PodmanProbeResult(state, exit_code=status)


__all__ = ["IsolationUnavailableError"]
