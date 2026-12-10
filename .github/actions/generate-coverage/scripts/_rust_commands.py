"""Validate Rust feature selections and build the cargo commands they drive.

The command builders are pure functions of the resolved selection, so a caller
can assert the exact argv without running Cargo. ``run_rust`` re-exports every
name here for its callers and tests.
"""

from __future__ import annotations

import typing as typ

import typer

if typ.TYPE_CHECKING:  # pragma: no cover - imported for annotations only
    import collections.abc as cabc

    from _rust_selection import CoverageTargets, FeatureSelection


#: Diagnostics ``check_feature_selection`` reports, keyed by the condition it
#: found. The rejection is fatal; the supersession is a warning.
FEATURE_SELECTION_CONFLICT = (
    "::error::all-features cannot be combined with a features list; "
    "--all-features already enables every feature"
)
FEATURE_SELECTION_SUPERSEDED = (
    "::warning::all-features supersedes with-default-features; "
    "--no-default-features is not passed"
)


def feature_selection_diagnostics(
    features: str, *, with_default: bool, all_features: bool
) -> tuple[str | None, str | None]:
    """Return the ``(error, warning)`` a feature selection deserves.

    A pure query, so the command builders can stay pure too. ``main`` turns
    the result into output and an exit code.
    """
    if not all_features:
        return None, None
    if features.strip():
        return FEATURE_SELECTION_CONFLICT, None
    if not with_default:
        return None, FEATURE_SELECTION_SUPERSEDED
    return None, None


def check_feature_selection(
    features: str, *, with_default: bool, all_features: bool
) -> None:
    """Report on a feature selection at the command boundary, or fail.

    ``--all-features`` already enables every feature a list could name, so a
    caller naming both is rejected rather than silently widened: accepting it
    would leave them believing a narrower set was measured than the one that
    ran.
    """
    error, warning = feature_selection_diagnostics(
        features, with_default=with_default, all_features=all_features
    )
    if warning is not None:
        typer.echo(warning, err=True)
    if error is not None:
        typer.echo(error, err=True)
        raise typer.Exit(1)


def feature_selection_args(
    features: str, *, with_default: bool, all_features: bool
) -> list[str]:
    """Return the Cargo feature flags shared by every invocation.

    A pure function: it neither validates nor reports. ``all_features`` wins
    outright, superseding both ``with_default`` and ``features``, so the
    contradictory pair ``--all-features --no-default-features`` can never be
    produced. ``check_feature_selection`` reports the selections this silently
    resolves.
    """
    if all_features:
        return ["--all-features"]
    args: list[str] = []
    if not with_default:
        args.append("--no-default-features")
    if features:
        args += ["--features", features]
    return args


def get_cargo_coverage_cmd(
    targets: CoverageTargets, selection: FeatureSelection
) -> list[str]:
    """Return the cargo llvm-cov command arguments.

    File formats (lcov, cobertura) omit ``--summary-only``: with it,
    cargo-llvm-cov exports only summary information, so the report lacks
    per-line execution records (LCOV ``DA`` lines, Cobertura ``<line>``
    elements) and consumers such as CodeScene cannot evaluate changed-line
    coverage. Other formats keep the flag so the streamed summary output
    remains parseable.

    ``selection.all_targets`` adds benches, examples, and every test target to
    the run. Doc tests are not among them; ``run_doctests`` covers those
    separately. ``selection.allow_no_tests`` adds ``--no-tests=pass`` so
    nextest, which exits 4 when it finds nothing to run, lets a crate without
    tests report zero coverage. It is a nextest option, so it is not rendered
    for a plain ``cargo llvm-cov`` run, which already tolerates an empty test
    set. ``selection.extra_cargo_args`` contains already-split Cargo argument
    tokens; they follow workspace and feature selection and precede the format
    and output arguments. Package-selection tokens suppress the default
    ``--workspace``.
    """
    args = ["llvm-cov"]
    if selection.use_nextest:
        args.append("nextest")
    args += ["--manifest-path", str(targets.manifest_path)]
    if (
        not _selects_packages(selection.extra_cargo_args)
        and "--workspace" not in selection.extra_cargo_args
    ):
        args.append("--workspace")
    if selection.use_nextest and selection.allow_no_tests:
        args.append("--no-tests=pass")
    if selection.all_targets:
        args.append("--all-targets")
    if targets.fmt not in ("lcov", "cobertura"):
        args.append("--summary-only")
    args += feature_selection_args(
        selection.features,
        with_default=selection.with_default,
        all_features=selection.all_features,
    )
    args += selection.extra_cargo_args
    args += [f"--{targets.fmt}", "--output-path", str(targets.out)]
    return args


def _selects_packages(args: cabc.Sequence[str]) -> bool:
    """Return whether Cargo arguments select packages explicitly."""
    return any(
        arg == "--package" or arg.startswith(("-p", "--package=")) for arg in args
    )


#: Cargo flags the auxiliary runners accept, with their value in the next token.
_VALUE_FLAGS = frozenset(
    {"-p", "--package", "--exclude", "--features", "-F", "--exclude-from-test"}
)
#: Cargo flags the auxiliary runners accept as a single token.
_FLAG_TOKENS = frozenset({"--all-features", "--no-default-features", "--workspace"})
#: ``cargo llvm-cov`` test exclusions, mapped to Cargo's package exclusion.
_TEST_EXCLUSION_FLAGS = frozenset({"--exclude-from-test"})

#: Cargo flags whose value is attached with ``=`` or as a suffix.
_ATTACHED_VALUE_PREFIXES = ("-p", "--package=", "--exclude=", "--features=")
#: ``-F<features>`` attaches its value as a suffix.
_SHORT_FEATURE_PREFIX = "-F"


def _is_short_feature(arg: str) -> bool:
    """Return whether *arg* is ``-F`` with an attached feature list."""
    return arg.startswith(_SHORT_FEATURE_PREFIX) and arg != _SHORT_FEATURE_PREFIX


def _is_passthrough(arg: str) -> bool:
    """Return whether *arg* is safe to pass through unchanged."""
    if arg in _FLAG_TOKENS:
        return True
    if arg.startswith(_ATTACHED_VALUE_PREFIXES):
        return True
    return _is_short_feature(arg)


def _translated_value_flag(arg: str, value: str) -> list[str]:
    """Return *arg* and *value*, mapping a test exclusion to ``--exclude``."""
    if arg in _TEST_EXCLUSION_FLAGS:
        return ["--exclude", value]
    return [arg, value]


def compatible_cargo_args(args: cabc.Sequence[str]) -> list[str]:
    """Return the Cargo arguments the auxiliary runners can also accept.

    The build-only warm-up and the doctest run use plain ``cargo
    nextest``/``cargo test``, which understand package selection and feature
    flags but not ``cargo llvm-cov``'s report-only options. ``--exclude-from-test``
    becomes Cargo's ``--exclude`` because both auxiliary runs execute test
    targets; ``--exclude-from-report`` is report-only and is left out.
    """
    selected: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("--exclude-from-test="):
            selected += ["--exclude", arg.partition("=")[2]]
            continue
        if arg in _VALUE_FLAGS and index < len(args):
            selected += _translated_value_flag(arg, args[index])
            index += 1
            continue
        if _is_passthrough(arg):
            selected.append(arg)
    return selected
