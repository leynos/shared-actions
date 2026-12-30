"""Simulate sandbox commands for validate-linux-packages.

Purpose
-------
Record commands and timeouts without launching a container.

Utility
-------
Use DummySandbox for successful runs and RaisingSandbox to exercise failures.

Usage
-----
>>> from pathlib import Path
>>> from tempfile import TemporaryDirectory
>>> calls = []
>>> with TemporaryDirectory() as root:
...     _ = DummySandbox(Path(root), calls).exec("ls", timeout=5)
>>> calls
[(('ls',), 5)]
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:  # pragma: no cover - typing helpers
    from pathlib import Path
else:  # pragma: no cover - runtime fallback
    Path = typ.Any


class DummySandbox:
    """Minimal sandbox session recording exec calls for assertions.

    Parameters
    ----------
    root : Path
        Directory to create for the session.
    calls : list
        Shared command and timeout history.

    Examples
    --------
    >>> from pathlib import Path
    >>> DummySandbox(Path.cwd(), []).isolation is None
    True

    Attributes
    ----------
    isolation : str | None
        Sandbox isolation mode. Tests can set this to simulate
        isolation-aware behaviour (for example ``"network"`` or
        ``"filesystem"``). Defaults to ``None`` to mirror the action's
        default isolation configuration.
    """

    def __init__(
        self, root: Path, calls: list[tuple[tuple[str, ...], int | None]]
    ) -> None:
        """Create ``root`` and record calls into the shared ``calls`` list."""
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._calls = calls
        self.isolation: str | None = None

    def exec(self, *args: str, timeout: int | None = None) -> str:
        """Record a simulated command.

        Parameters
        ----------
        *args : str
            Command and arguments.
        timeout : int, optional
            Requested timeout in seconds.

        Returns
        -------
        str
            Empty standard output.

        Examples
        --------
        >>> from pathlib import Path
        >>> DummySandbox(Path.cwd(), []).exec("ls")
        ''
        """
        self._calls.append((tuple(args), timeout))
        return ""


@dataclasses.dataclass(frozen=True)
class SandboxFailure:
    """Describe a command that should fail inside a sandbox.

    Parameters
    ----------
    command : tuple of str
        Exact argument sequence to match.
    error : Exception
        Exception to raise on a match.
    cause : BaseException, optional
        Original cause to chain to the error.

    Examples
    --------
    >>> SandboxFailure(("ls",), OSError()).command
    ('ls',)
    """

    command: tuple[str, ...]
    error: Exception
    cause: BaseException | None = None


@dataclasses.dataclass
class SandboxContext:
    """Configuration for sandboxes used in tests.

    Parameters
    ----------
    root : Path
        Sandbox directory.
    calls : list
        Shared command and timeout history.
    failure : SandboxFailure
        Command failure to simulate.

    Examples
    --------
    >>> from pathlib import Path
    >>> failure = SandboxFailure(("ls",), OSError())
    >>> SandboxContext(Path.cwd(), [], failure).calls
    []
    """

    root: Path
    calls: list[tuple[tuple[str, ...], int | None]]
    failure: SandboxFailure


class RaisingSandbox(DummySandbox):
    """Sandbox variant that raises the configured error for specific commands.

    Parameters
    ----------
    context : SandboxContext
        Session directory, shared call log and failure rule.

    Examples
    --------
    >>> from pathlib import Path
    >>> failure = SandboxFailure(("ls",), OSError())
    >>> sandbox = RaisingSandbox(SandboxContext(Path.cwd(), [], failure))
    >>> sandbox.exec("pwd")
    ''
    """

    def __init__(self, context: SandboxContext) -> None:
        """Wrap the sandbox described by ``context`` and keep its failure."""
        super().__init__(context.root, context.calls)
        self._failure = context.failure

    def exec(self, *args: str, timeout: int | None = None) -> str:
        """Record a command and apply the configured failure rule.

        Parameters
        ----------
        *args : str
            Command and arguments to match.
        timeout : int, optional
            Requested timeout in seconds.

        Returns
        -------
        str
            Empty standard output on success.

        Raises
        ------
        Exception
            The configured error when the command matches.

        Examples
        --------
        >>> from pathlib import Path
        >>> failure = SandboxFailure(("ls",), OSError("failed"))
        >>> RaisingSandbox(SandboxContext(Path.cwd(), [], failure)).exec("ls")
        Traceback (most recent call last):
        ...
        OSError: failed
        """
        if tuple(args) == self._failure.command:
            self._calls.append((tuple(args), timeout))
            if self._failure.cause is not None:
                raise self._failure.error from self._failure.cause
            raise self._failure.error
        return super().exec(*args, timeout=timeout)
