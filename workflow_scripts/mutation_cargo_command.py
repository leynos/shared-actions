"""Supply typed Cargo context and commands to ``mutation_run_cargo``.

``mutation_cargo_invocation`` owns ``MutantsInvocation`` and validates shard
bounds and tuple-based inputs without importing a command or CLI framework.
The target and its shard errors remain re-exported here for Python callers.
``build_arguments`` constructs Cargo arguments without looking up executables.
``cargo_command`` preserves command bindings and applies a nonempty
``RUSTFLAGS`` replacement only to the child, removing
``CARGO_ENCODED_RUSTFLAGS`` there.

``mutation_cargo_context`` supplies ``CommandProvider``, ``CargoContext`` and
``CargoExecution``, re-exported here for Python callers. Tests and embedded
callers inject providers through this interface. ``prepare_cargo_command``
resolves effective cwd once and ``execute_cargo_command`` executes that child.
``mutation_cargo_cli`` constructs invocation values from workflow inputs, while
``mutation_run_cargo`` coordinates these command boundaries with inventory
acquisition and outcome reporting.
"""

from __future__ import annotations

import pathlib
import re
import typing as typ

from plumbum import RETCODE, local
from plumbum.commands.base import BoundCommand, BoundEnvCommand, ConcreteCommand

if typ.TYPE_CHECKING:
    from plumbum.commands.base import BaseCommand

if __package__:
    from .mutation_cargo_context import (
        CargoContext as CargoContext,
    )
    from .mutation_cargo_context import (
        CargoExecution as CargoExecution,
    )
    from .mutation_cargo_context import (
        CommandProvider as CommandProvider,
    )
    from .mutation_cargo_invocation import (
        InvalidShardCountError as InvalidShardCountError,
    )
    from .mutation_cargo_invocation import (
        InvalidShardIndexError as InvalidShardIndexError,
    )
    from .mutation_cargo_invocation import (
        MutantsInvocation as MutantsInvocation,
    )
else:
    import mutation_cargo_invocation
    from mutation_cargo_context import (
        CargoContext as CargoContext,
    )
    from mutation_cargo_context import (
        CargoExecution as CargoExecution,
    )
    from mutation_cargo_context import (
        CommandProvider as CommandProvider,
    )

    InvalidShardCountError = mutation_cargo_invocation.InvalidShardCountError
    InvalidShardIndexError = mutation_cargo_invocation.InvalidShardIndexError
    MutantsInvocation = mutation_cargo_invocation.MutantsInvocation


def build_arguments(invocation: MutantsInvocation) -> list[str]:
    """Build the ``cargo mutants`` argument list for one matrix target.

    Parameters
    ----------
    invocation : MutantsInvocation
        Target configuration (scoped files, sharding, excludes).

    Returns
    -------
    list[str]
        Arguments for ``cargo``, starting with ``mutants``.

    Examples
    --------
    ``build_arguments(MutantsInvocation(files=("src/lib.rs",)))[-2:]`` returns
    ``["--file", "src/lib.rs"]`` after the default mutants arguments. A target
    other than the repository root also names its output directory, and names each
    file and exclusion relative to every directory that may be its workspace root.
    """
    arguments = [
        "mutants",
        "--in-place",
        "--timeout-multiplier",
        invocation.timeout_multiplier,
    ]
    if invocation.target_dir != ".":
        arguments.extend(["--dir", invocation.target_dir])
    if invocation.shard_count > 1:
        arguments.extend(["--shard", f"{invocation.shard}/{invocation.shard_count}"])
    arguments.extend(_output_arguments(invocation))
    arguments.extend(_scope_arguments(invocation))
    arguments.extend(invocation.extra_args)
    return arguments


def _output_arguments(invocation: MutantsInvocation) -> list[str]:
    """Keep the results of a crate target beside the crate.

    The default is the workspace root, which for a nested workspace's crate is
    neither the crate nor the repository root.
    """
    if invocation.target_dir == "." or _names_an_output(invocation.extra_args):
        return []
    return ["--output", invocation.target_dir]


def _scope_arguments(invocation: MutantsInvocation) -> list[str]:
    """Select the changed files and drop the excluded ones."""
    scoped = [("--file", name) for name in invocation.files]
    scoped += [("--exclude", glob) for glob in invocation.exclude_globs]
    return [
        argument
        for option, pattern in scoped
        for alternative in _path_patterns(invocation.target_dir, pattern)
        for argument in (option, alternative)
    ]


def _names_an_output(extra_args: tuple[str, ...]) -> bool:
    """Return whether the caller already chose where ``mutants.out`` goes."""
    return any(
        argument.startswith("-o") or argument.partition("=")[0] == "--output"
        for argument in extra_args
    )


def _path_patterns(target_dir: str, pattern: str) -> list[str]:
    """Express a pattern relative to every possible workspace root.

    cargo-mutants matches ``--file`` and ``--exclude`` against paths relative to
    the workspace root. That is the crate itself for a crate on its own, but a parent
    directory for a crate in a nested workspace. Patterns are alternatives, and
    cargo-mutants considers only the target's own package, so the patterns for
    the other directories match nothing. Directory names are escaped, because
    they are literal and one malformed pattern rejects the whole run. A pattern
    without a slash already matches at any depth, so it is left alone.

    Returns
    -------
    list[str]
        The patterns, from the crate outwards to the repository root.
    """
    if "/" not in pattern:
        return [pattern]
    patterns = [pattern]
    for part in reversed(pathlib.PurePosixPath(target_dir).parts):
        literal = re.sub(r"[*?\[{}]", r"[\g<0>]", part)
        patterns.append(f"{literal}/{patterns[-1]}")
    return patterns


def cargo_command(
    provider: CommandProvider, arguments: list[str], rustflags: str
) -> BaseCommand:
    """Build a Cargo command with an optional child-only flag replacement.

    Parameters
    ----------
    provider : CommandProvider
        The caller's command provider. For an override, Cargo must resolve to
        a concrete command, optionally wrapped with argument, environment or
        working-directory bindings. These bindings remain effective.
    arguments : list[str]
        Cargo arguments, including the ``mutants`` subcommand.
    rustflags : str
        Literal replacement flags; empty preserves the inherited environment.

    Returns
    -------
    BaseCommand
        Cargo directly, or its preserved bindings around ``env -u`` executing
        the same resolved Cargo binary with literal replacement flags.

    Raises
    ------
    CommandNotFound
        If the provider cannot resolve a required executable.
    ValueError
        If the replacement contains a newline, carriage return or NUL.
    TypeError
        If an override receives a compound command instead of a concrete
        command with the supported bindings. Empty flags retain direct binding.

    Examples
    --------
    ``cargo_command(local, ["mutants"], "-D warnings")`` replaces Rustflags
    only for that child and removes its inherited encoded Rustflags.
    """
    if any(character in rustflags for character in ("\r", "\n", "\0")):
        message = "rustflags must be a single line without CR, LF or NUL"
        raise ValueError(message)
    cargo = provider["cargo"]
    if not rustflags:
        return cargo[arguments]
    return _rebind_cargo(cargo, provider["env"], rustflags)[arguments]


def _retain_environment(cargo: BaseCommand) -> BaseCommand:
    """Keep concrete defaults when Plumbum passes an empty env with the cwd."""
    if isinstance(cargo, ConcreteCommand) and cargo.env:
        return BoundEnvCommand(cargo, env=cargo.env)
    return cargo


def _rebind_cargo(
    cargo: BaseCommand, environment_command: BaseCommand | None, rustflags: str
) -> BaseCommand:
    """Retain bindings and concrete environment before optional replacement."""
    match cargo:
        case BoundCommand(cmd=inner, args=arguments):
            return BoundCommand(
                _rebind_cargo(inner, environment_command, rustflags), arguments
            )
        case BoundEnvCommand(cmd=inner, env=environment, cwd=directory):
            return BoundEnvCommand(
                _rebind_cargo(inner, environment_command, rustflags),
                env=environment,
                cwd=directory,
            )
        case _ if environment_command is None:
            return _retain_environment(cargo)
        case ConcreteCommand() if environment_command is not None:
            return _replace_rustflags(cargo, environment_command, rustflags)
        case _:
            message = (
                "rustflags override requires a concrete Cargo command with argument, "
                "environment or working-directory bindings"
            )
            raise TypeError(message)


def _replace_rustflags(
    cargo: ConcreteCommand, environment_command: BaseCommand, rustflags: str
) -> BaseCommand:
    """Replace child Rustflags while retaining concrete environment and cwd."""
    replacement = environment_command[
        "-u", "CARGO_ENCODED_RUSTFLAGS", "RUSTFLAGS=" + rustflags, cargo.executable
    ]
    if cargo.env or cargo.cwd is not None:
        return BoundEnvCommand(replacement, env=cargo.env, cwd=cargo.cwd)
    return replacement


def prepare_cargo_command(
    provider: CommandProvider,
    arguments: list[str],
    rustflags: str,
    *,
    base_directory: pathlib.Path,
) -> CargoExecution:
    """Prepare execution and inventory context from a single Cargo lookup.

    Parameters
    ----------
    provider : CommandProvider
        Executable lookup dependency shared with ``cargo_command``.
    arguments : list[str]
        Cargo arguments, including the ``mutants`` subcommand.
    rustflags : str
        Literal replacement, or empty to preserve inherited flag values.

    base_directory : pathlib.Path
        Explicit absolute fallback directory when Cargo has no cwd binding.

    Returns
    -------
    CargoExecution
        Command bound to its effective working directory and that directory.

    Raises
    ------
    ValueError
        If ``base_directory`` is not absolute.

    Examples
    --------
    ``prepare_cargo_command(local, args, "", base_directory=path)`` binds the cwd.
    """
    if not base_directory.is_absolute():
        message = "base_directory must be absolute"
        raise ValueError(message)
    command = cargo_command(provider, arguments, rustflags)
    directory = _command_working_directory(command, base_directory)
    command = _rebind_cargo(command, None, "")
    return CargoExecution(command.with_cwd(str(directory)), directory)


def _command_working_directory(
    command: BaseCommand, base_directory: pathlib.Path
) -> pathlib.Path:
    """Resolve the outermost working-directory binding used by Plumbum."""
    while True:
        match command:
            case BoundEnvCommand(cwd=directory) if directory is not None:
                return base_directory / directory
            case BoundCommand(cmd=inner) | BoundEnvCommand(cmd=inner):
                command = inner
            case ConcreteCommand(cwd=directory) if directory is not None:
                return base_directory / directory
            case _:
                return base_directory


def default_working_directory() -> pathlib.Path:
    """Capture the default Plumbum directory at the execution boundary.

    Returns
    -------
    pathlib.Path
        Current default child directory, before command preparation begins.

    Examples
    --------
    ``CargoContext(local, default_working_directory())`` captures the default.
    """
    return pathlib.Path(str(local.cwd))


def execute_cargo_command(execution: CargoExecution) -> int:
    """Execute one prepared Cargo child in the foreground.

    Parameters
    ----------
    execution : CargoExecution
        Command already bound to its explicit working directory.

    Returns
    -------
    int
        Cargo-mutants status, without interpreting or reporting it.

    Examples
    --------
    ``execute_cargo_command(execution)`` preserves the child's terminal output.
    """
    return execution.command & RETCODE(FG=True)
