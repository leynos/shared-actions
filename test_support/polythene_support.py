"""Polythene command and rootfs lifetimes with explicit caller operations."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import subprocess
import tempfile
import typing as typ
from pathlib import Path

from plumbum.commands.processes import ProcessExecutionError, ProcessTimedOut

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class IsolationUnavailableError(RuntimeError):
    """Raised when container isolation cannot be established."""

    EMPTY_UID_MESSAGE = "polythene pull returned empty uid"


@dc.dataclass(frozen=True)
class PolytheneOperations:
    """Keep the facade's command, execution and optional image-refresh callbacks."""

    command: cabc.Callable[..., str]
    execute: cabc.Callable[..., str]
    refresh: cabc.Callable[[str], None]


def run_polythene(
    polythene: tuple[str, ...],
    args: tuple[str, ...],
    *,
    run_command: cabc.Callable[[cabc.Sequence[str | Path]], str],
) -> str:
    """Execute Polythene through the caller's command runner and error boundary."""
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
    """Own the exported rootfs until the caller finishes its isolated commands."""
    with tempfile.TemporaryDirectory() as store:
        try:
            if refresh_registry_image:
                operations.refresh(image)
            pull_output = operations.command(polythene, "pull", image, "--store", store)
        except (
            ProcessExecutionError,
            subprocess.CalledProcessError,
        ) as exc:  # pragma: no cover - exercised in CI only
            raise IsolationUnavailableError(str(exc)) from exc
        uid = pull_output.splitlines()[-1].strip()
        if not uid:
            raise IsolationUnavailableError(IsolationUnavailableError.EMPTY_UID_MESSAGE)
        try:
            operations.execute(polythene, uid, store, "true")
        except (
            ProcessExecutionError,
            subprocess.CalledProcessError,
        ) as exc:  # pragma: no cover - exercised in CI only
            raise IsolationUnavailableError(str(exc)) from exc
        yield uid, Path(store)


def podman_available(
    *, executable: str | None, probe: cabc.Callable[[str], int]
) -> bool:
    """Probe the caller's Podman runtime through its explicit command callback."""
    if executable is None:
        return False
    try:
        return probe(executable) == 0
    except (OSError, ProcessExecutionError, ProcessTimedOut):
        return False


__all__ = ["IsolationUnavailableError"]
