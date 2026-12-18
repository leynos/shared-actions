"""Define injectable Cargo lookup and immutable execution context values.

``CommandProvider`` defines injectable executable lookup. ``CargoContext``
pairs that dependency with an absolute fallback directory, and ``CargoExecution``
pairs a prepared child command with its effective working directory.

``mutation_cargo_command`` re-exports these values and prepares commands from
the explicit context. ``mutation_run_cargo`` captures that context at its
composition boundary, keeping command construction and inventory queries
independent of ambient directory state.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib

    from plumbum.commands.base import BaseCommand


class CommandProvider(typ.Protocol):
    """Resolve a named executable without prescribing execution policy.

    ``main`` defaults to Plumbum's local provider. Tests and embedded callers
    can supply this narrower interface to control tool lookup explicitly.
    Concrete commands may carry argument, environment, and working-directory
    bindings. An override preserves these bindings. Compound pipelines and
    redirections are unsupported for a Rustflags override.
    """

    def __getitem__(self, name: str) -> BaseCommand:
        """Resolve one executable by name.

        Parameters
        ----------
        name : str
            Tool name, such as ``cargo`` or ``env``.

        Returns
        -------
        BaseCommand
            Command supporting Plumbum argument binding and execution. Cargo
            may wrap a concrete command with arguments, environment or a
            working directory; overrides reject compound command trees.

        Examples
        --------
        ``provider["cargo"]`` resolves Cargo through the supplied dependency.
        """
        ...


@dataclasses.dataclass(frozen=True, slots=True)
class CargoContext:
    """Pair executable lookup with an explicit unbound-child directory.

    Attributes
    ----------
    provider : CommandProvider
        Executable lookup dependency supplied by the Python caller.
    working_directory : pathlib.Path
        Absolute fallback directory when Cargo has no working-directory binding.

    Raises
    ------
    ValueError
        If the working directory is not absolute.

    Examples
    --------
    ``main(provider=CargoContext(local, path))`` supplies explicit child context.
    """

    provider: CommandProvider
    working_directory: pathlib.Path

    def __post_init__(self) -> None:
        """Reject ambiguous relative context before any executable lookup."""
        if not self.working_directory.is_absolute():
            message = "working_directory must be absolute"
            raise ValueError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class CargoExecution:
    """Keep the prepared child command and its effective working directory.

    Attributes
    ----------
    command : BaseCommand
        Cargo command with all original bindings and requested arguments.
    working_directory : pathlib.Path
        Explicit directory used by the child and relative inventory paths.

    Examples
    --------
    ``CargoExecution(command, path)`` pairs the child with its working directory.
    """

    command: BaseCommand
    working_directory: pathlib.Path
