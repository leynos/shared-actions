"""Translate workflow CLI inputs into explicit cargo-mutants target values.

The runner registers its grouped Python entrypoint here. Cyclopts resolves the
flat options and ``INPUT_*`` variables into an adapter record, which constructs
``mutation_cargo_invocation.MutantsInvocation`` before calling the runner.
"""

from __future__ import annotations

import dataclasses
import shlex
import typing as typ

from cyclopts import App, Parameter

if __package__:
    from .mutation_cargo_invocation import (
        InvalidShardCountError,
        InvalidShardIndexError,
        MutantsInvocation,
    )
    from .output import fail
else:
    import mutation_cargo_invocation
    from output import fail  # type: ignore[import-not-found,no-redef]

    InvalidShardCountError = mutation_cargo_invocation.InvalidShardCountError
    InvalidShardIndexError = mutation_cargo_invocation.InvalidShardIndexError
    MutantsInvocation = mutation_cargo_invocation.MutantsInvocation


class _MutationRunner(typ.Protocol):
    """Accept explicit target and flag settings at the runner boundary."""

    def __call__(
        self, *, invocation: MutantsInvocation, rustflags: str, allow_no_mutants: bool
    ) -> None:
        """Execute a resolved target with its literal Rustflags policy."""
        ...


@dataclasses.dataclass(frozen=True, slots=True)
class _CliInvocation:
    """Bind the workflow's flat target options and environment names."""

    files: typ.Annotated[str, Parameter(env_var="INPUT_FILES")] = ""
    shard: typ.Annotated[int, Parameter(env_var="INPUT_SHARD")] = 0
    shard_count: typ.Annotated[int, Parameter(env_var="INPUT_SHARD_COUNT")] = 1
    timeout_multiplier: typ.Annotated[
        str, Parameter(env_var="INPUT_TIMEOUT_MULTIPLIER")
    ] = "3"
    exclude_globs: typ.Annotated[str, Parameter(env_var="INPUT_EXCLUDE_GLOBS")] = ""
    extra_args: typ.Annotated[str, Parameter(env_var="INPUT_EXTRA_ARGS")] = ""
    target_dir: typ.Annotated[str, Parameter(env_var="INPUT_DIR")] = "."

    def to_invocation(self) -> MutantsInvocation:
        """Construct the plain target value from resolved adapter fields."""
        return MutantsInvocation(
            files=tuple(self.files.split()),
            shard=self.shard,
            shard_count=self.shard_count,
            timeout_multiplier=self.timeout_multiplier,
            exclude_globs=tuple(
                g.strip() for g in self.exclude_globs.split(",") if g.strip()
            ),
            extra_args=tuple(shlex.split(self.extra_args)),
            target_dir=self.target_dir,
        )


_DEFAULT_CLI_INVOCATION: typ.Final = _CliInvocation()


def register_cli(app: App, runner: _MutationRunner) -> None:
    """Register the workflow's flat options around its grouped Python runner.

    Parameters
    ----------
    app : App
        Cyclopts application used by package and direct-script entrypoints.
    runner : _MutationRunner
        Callable receiving explicit target settings and flag-policy values.

    Examples
    --------
    ``register_cli(app, main)`` exposes ``--files`` and ``INPUT_FILES`` while
    keeping Python calls such as ``main(invocation=MutantsInvocation(...))``.
    """

    @app.default
    def cli_main(
        *,
        invocation: typ.Annotated[
            _CliInvocation, Parameter(name="*")
        ] = _DEFAULT_CLI_INVOCATION,
        rustflags: typ.Annotated[str, Parameter(env_var="INPUT_RUSTFLAGS")] = "",
        allow_no_mutants: typ.Annotated[
            str, Parameter(env_var="INPUT_ALLOW_NO_MUTANTS")
        ] = "false",
    ) -> None:
        """Resolve flat workflow options and pass explicit values to the runner."""
        try:
            target = invocation.to_invocation()
        except InvalidShardCountError as error:
            fail(f"shard-count must be at least 1, got {error.shard_count}")
        except InvalidShardIndexError as error:
            fail(f"shard must be in [0, {error.shard_count}), got {error.shard}")
        except ValueError as error:
            fail(str(error))
        runner(
            invocation=target,
            rustflags=rustflags,
            allow_no_mutants=allow_no_mutants.strip().lower() == "true",
        )


def create_app(runner: _MutationRunner) -> App:
    """Construct the registered CLI used by imported and executable entrypoints.

    Parameters
    ----------
    runner : _MutationRunner
        Grouped Python callback invoked after resolving flat workflow inputs.

    Returns
    -------
    App
        Registered Cyclopts application, ready for direct Python invocation.

    Examples
    --------
    ``create_app(main)(["--help"])`` displays the workflow's flat options.
    """
    application = App()
    register_cli(application, runner)
    return application
