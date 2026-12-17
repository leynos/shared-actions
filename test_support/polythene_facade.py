"""Bind packaging wrappers to ``test_support.polythene_support``.

Add typed rootfs handles and lazy per-facade dependency lookup while preserving
command, execution, tool-runner and registry-refresh seams for action tests.
"""

from __future__ import annotations

import contextlib
import dataclasses as dc
import typing as typ

from test_support import polythene_support

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


@dc.dataclass(frozen=True, slots=True)
class _Dependencies:
    """Current command callbacks used by the packaging facade."""

    command: cabc.Callable[..., str]
    execute: cabc.Callable[..., str]
    run_tool_command: cabc.Callable[[cabc.Sequence[str | Path]], str]
    refresh_registry_image: cabc.Callable[[str], None]


class _Command(typ.Protocol):
    """Callable Polythene command wrapper."""

    def __call__(self, polythene: tuple[str, ...], *args: str) -> str:
        """Run the command and return standard output."""
        ...


class _Execute(typ.Protocol):
    """Callable wrapper for commands running inside the exported rootfs."""

    def __call__(
        self, polythene: tuple[str, ...], uid: str, store: str, *cmd: str
    ) -> str:
        """Run the supplied command in the exported rootfs."""
        ...


@dc.dataclass(slots=True)
class PolytheneRootfs:
    """Descriptor for an exported rootfs owned by an active context.

    Attributes
    ----------
    command : tuple[str, ...]
        Executable and fixed Polythene options.
    uid : str
        Identifier returned by rootfs pull.
    store : Path
        Temporary store, valid only while its context is active.

    Parameters
    ----------
    command : tuple[str, ...]
        Executable and fixed options for Polythene.
    uid : str
        Identifier returned by the rootfs pull operation.
    store : Path
        Temporary store owned by the active rootfs context.
    """

    command: tuple[str, ...]
    uid: str
    store: Path

    def exec(self, *cmd: str) -> str:
        """Run a command in this rootfs while its store remains alive.

        Parameters
        ----------
        *cmd : str
            Command and arguments to execute.

        Returns
        -------
        str
            Standard output returned by the Polythene runner.

        Raises
        ------
        NotImplementedError
            This unbound base handle was constructed directly. Use the handle
            type supplied by ``make_polythene_facade``.
        ProcessExecutionError
            The runner reports a nonzero process exit; other runner exceptions
            propagate unchanged.
        """
        return self._execute_command(*cmd)

    def _execute_command(self, *cmd: str) -> str:
        """Run the current facade callback for this rootfs handle."""
        message = "PolytheneRootfs must be created by a facade"
        raise NotImplementedError(message)

    @property
    def root(self) -> Path:
        """Return the exported root path.

        Returns
        -------
        Path
            The UID directory inside the temporary store, usable only while
            its rootfs context remains active.
        """
        return self.store / self.uid


class _Rootfs(typ.Protocol):
    """Callable rootfs context-manager factory with explicit options."""

    def __call__(
        self,
        polythene: tuple[str, ...],
        image: str,
        *,
        refresh_registry_image: bool = False,
    ) -> contextlib.AbstractContextManager[PolytheneRootfs]:
        """Yield the rootfs while its temporary store remains alive."""
        ...


@dc.dataclass(frozen=True, slots=True)
class _Functions:
    """Public wrappers created around the late-bound facade callbacks."""

    rootfs_type: type[PolytheneRootfs]
    command: _Command
    execute: _Execute
    rootfs: _Rootfs


@dc.dataclass(frozen=True, slots=True)
class _FacadeOperations:
    """Keep typed wrapper operations bound to one facade's dependency provider."""

    dependencies: cabc.Callable[[], _Dependencies]
    rootfs_type: type[PolytheneRootfs]

    def command(self, polythene: tuple[str, ...], *args: str) -> str:
        """Run Polythene and return its standard output.

        Parameters
        ----------
        polythene : tuple[str, ...]
            Executable and fixed command-line options.
        *args : str
            Arguments appended to the invocation.

        Returns
        -------
        str
            Standard output returned by the command adapter.

        Raises
        ------
        ProcessExecutionError
            If the runner reports a nonzero process exit. Other runner
            exceptions propagate unchanged.
        """
        current = self.dependencies()
        return polythene_support.run_polythene(
            polythene, args, run_command=current.run_tool_command
        )

    def execute(
        self, polythene: tuple[str, ...], uid: str, store: str, *cmd: str
    ) -> str:
        """Run a command inside an exported Polythene rootfs.

        Parameters
        ----------
        polythene : tuple[str, ...]
            Executable and fixed command-line options.
        uid : str
            Identifier returned by the rootfs pull operation.
        store : str
            Store that owns the exported rootfs.
        *cmd : str
            Command and arguments to execute in the rootfs.

        Returns
        -------
        str
            Standard output returned by the command adapter.

        Raises
        ------
        ProcessExecutionError
            If the runner reports a nonzero process exit. Other runner
            exceptions propagate unchanged.
        """
        return self.dependencies().command(
            polythene, "exec", uid, "--store", store, "--", *cmd
        )

    @contextlib.contextmanager
    def rootfs(
        self,
        polythene: tuple[str, ...],
        image: str,
        *,
        refresh_registry_image: bool = False,
    ) -> typ.Iterator[PolytheneRootfs]:
        """Yield a verified exported rootfs for the duration of a context.

        Parameters
        ----------
        polythene : tuple[str, ...]
            Executable and fixed options.
        image : str
            Image passed to pull.
        refresh_registry_image : bool, optional
            Pull the image from its registry before export when true.

        Yields
        ------
        PolytheneRootfs
            Handle whose temporary store is valid only inside this context.

        Raises
        ------
        IsolationUnavailableError
            Pull output has no UID, or a refresh, pull or probe callback raises
            ``ProcessExecutionError`` or ``subprocess.CalledProcessError``.
            Other exceptions, including timeouts, propagate.
        """
        current = self.dependencies()
        operations = polythene_support.PolytheneOperations(
            command=current.command,
            execute=current.execute,
            refresh=current.refresh_registry_image,
        )
        with polythene_support.rootfs_scope(
            polythene,
            image,
            refresh_registry_image=refresh_registry_image,
            operations=operations,
        ) as (uid, store):
            yield self.rootfs_type(
                command=polythene,
                uid=uid,
                store=store,
            )


def make_polythene_facade(
    dependencies: cabc.Callable[[], _Dependencies],
) -> _Functions:
    """Create public wrappers that resolve the current command seams on use.

    Parameters
    ----------
    dependencies : Callable[[], _Dependencies]
        Return the current command, execute, runner and refresh callbacks.

    Returns
    -------
    _Functions
        Rootfs handle type and wrappers for command execution and scoped export.
    """

    class FacadeRootfs(PolytheneRootfs):
        """Rootfs handle bound to this facade's current dependencies."""

        __slots__ = ()

        def _execute_command(self, *cmd: str) -> str:
            """Resolve this facade's current execute callback on every call."""
            return dependencies().execute(
                self.command, self.uid, self.store.as_posix(), *cmd
            )

    operations = _FacadeOperations(dependencies, FacadeRootfs)
    return _Functions(
        rootfs_type=FacadeRootfs,
        command=operations.command,
        execute=operations.execute,
        rootfs=operations.rootfs,
    )


__all__ = ["PolytheneRootfs", "_Dependencies", "_Functions", "make_polythene_facade"]
