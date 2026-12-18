"""Bind Polythene operations to immutable command dependencies.

The facade owns wrapper construction; ``polythene_support`` owns rootfs
process handling and temporary-store lifetime.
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
    """Immutable callbacks required by one Polythene facade."""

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

    Parameters
    ----------
    command : tuple[str, ...]
        Executable and fixed options for Polythene.
    uid : str
        Identifier returned by rootfs pull.
    store : Path
        Temporary store owned by the active rootfs context.

    Examples
    --------
    A handle yielded by ``facade.rootfs(...)`` runs ``handle.exec("true")``
    while its context keeps the store alive.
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
            supplied by ``make_polythene_facade``.
        ProcessExecutionError
            The runner reports a nonzero process exit; other runner exceptions
            propagate unchanged.

        Examples
        --------
        ``rootfs.exec("printf", "hello world")`` passes both arguments
        separately to the captured Polythene execution callback.
        """
        return self._execute_command(*cmd)

    def _execute_command(self, *cmd: str) -> str:
        """Reject execution on an unbound base handle."""
        message = "PolytheneRootfs must be created by a facade"
        raise NotImplementedError(message)

    @property
    def root(self) -> Path:
        """Return the exported root path while its context remains active.

        Returns
        -------
        Path
            UID directory inside the temporary store owned by the active
            rootfs context.

        Examples
        --------
        ``rootfs.root`` identifies the exported directory for this handle.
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
    """Public wrappers created around one facade's fixed dependencies."""

    rootfs_type: type[PolytheneRootfs]
    command: _Command
    execute: _Execute
    rootfs: _Rootfs


@dc.dataclass(frozen=True, slots=True)
class _FacadeOperations:
    """Apply one immutable dependency set to the shared rootfs lifecycle."""

    dependencies: _Dependencies

    def command(self, polythene: tuple[str, ...], *args: str) -> str:
        """Run Polythene through the explicitly supplied command adapter."""
        return polythene_support.run_polythene(
            polythene,
            args,
            run_command=self.dependencies.run_tool_command,
        )

    def execute(
        self, polythene: tuple[str, ...], uid: str, store: str, *cmd: str
    ) -> str:
        """Run a command in a rootfs through the same command dependency."""
        return self.command(polythene, "exec", uid, "--store", store, "--", *cmd)

    def rootfs_scope(
        self,
        polythene: tuple[str, ...],
        image: str,
        *,
        refresh_registry_image: bool,
    ) -> contextlib.AbstractContextManager[tuple[str, Path]]:
        """Pull and probe a rootfs with callbacks from this facade only."""
        operations = polythene_support.PolytheneOperations(
            command=self.command,
            execute=self.execute,
            refresh=self.dependencies.refresh_registry_image,
        )
        return polythene_support.rootfs_scope(
            polythene,
            image,
            refresh_registry_image=refresh_registry_image,
            operations=operations,
        )


def make_polythene_facade(dependencies: _Dependencies) -> _Functions:
    """Create wrappers that use the supplied immutable command callbacks.

    Parameters
    ----------
    dependencies : _Dependencies
        Tool-runner and registry-refresh callbacks for this facade.

    Returns
    -------
    _Functions
        Rootfs handle type and wrappers for command execution and scoped export.

    Examples
    --------
    ``facade.command(("polythene",), "--version")`` runs the version command
    through the runner captured by this facade.
    """
    operations = _FacadeOperations(dependencies)

    class FacadeRootfs(PolytheneRootfs):
        """Rootfs handle bound to this facade's execution operation."""

        __slots__ = ()

        def _execute_command(self, *cmd: str) -> str:
            """Run through the operation captured when the facade was built."""
            return operations.execute(
                self.command, self.uid, self.store.as_posix(), *cmd
            )

    @contextlib.contextmanager
    def rootfs(
        polythene: tuple[str, ...],
        image: str,
        *,
        refresh_registry_image: bool = False,
    ) -> typ.Iterator[PolytheneRootfs]:
        """Yield a verified rootfs handle for its temporary-store lifetime.

        Parameters
        ----------
        polythene : tuple[str, ...]
            Executable and fixed Polythene options.
        image : str
            Image passed to pull and probe.
        refresh_registry_image : bool, optional
            Refresh the registry image first when true.

        Yields
        ------
        PolytheneRootfs
            Handle whose store is removed when this context exits.

        Raises
        ------
        IsolationUnavailableError
            Pull output has no UID, or refresh, pull or probe raises
            ``ProcessExecutionError`` or ``subprocess.CalledProcessError``.
            The wrapper's later ``exec`` calls occur outside this boundary.

        Examples
        --------
        ``with facade.rootfs(("polythene",), image) as rootfs:`` yields a
        verified handle whose store is released when the block exits.
        """
        with operations.rootfs_scope(
            polythene, image, refresh_registry_image=refresh_registry_image
        ) as (uid, store):
            yield FacadeRootfs(command=polythene, uid=uid, store=store)

    return _Functions(
        rootfs_type=FacadeRootfs,
        command=operations.command,
        execute=operations.execute,
        rootfs=rootfs,
    )


__all__ = ["PolytheneRootfs", "_Dependencies", "_Functions", "make_polythene_facade"]
