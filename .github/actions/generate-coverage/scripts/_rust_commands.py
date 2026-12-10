"""Validate Rust feature selections and build the cargo commands they drive.

The command builders are pure functions of the resolved selection, so a caller
can assert the exact argv without running Cargo. ``run_rust`` re-exports every
name here for its callers and tests.
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ

if typ.TYPE_CHECKING:  # pragma: no cover - imported for annotations only
    import collections.abc as cabc

    from _rust_selection import CoverageTargets, FeatureSelection


#: Diagnostics ``feature_diagnostics`` reports, keyed by the condition it found.
#: The rejection is fatal; the supersession is a warning.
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

    A pure query, so the command builders can stay pure too. The command
    boundary turns the result into output and an exit code.
    """
    if not all_features:
        return None, None
    if features.strip():
        return FEATURE_SELECTION_CONFLICT, None
    return None, (None if with_default else FEATURE_SELECTION_SUPERSEDED)


def feature_selection_args(
    features: str, *, with_default: bool, all_features: bool
) -> list[str]:
    """Return the Cargo feature flags shared by every invocation.

    A pure function: it neither validates nor reports. ``all_features`` wins
    outright, superseding both ``with_default`` and ``features``, so the
    contradictory pair ``--all-features --no-default-features`` can never be
    produced. ``feature_diagnostics`` reports the selections this silently
    resolves.
    """
    if all_features:
        return ["--all-features"]
    defaults = [] if with_default else ["--no-default-features"]
    selected = ["--features", features] if features else []
    return [*defaults, *selected]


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
    ``--workspace``, and an explicit ``--workspace`` or its ``--all`` alias
    replaces it rather than repeating it.
    """
    args = ["llvm-cov"]
    if selection.use_nextest:
        args.append("nextest")
    args += ["--manifest-path", str(targets.manifest_path)]
    if not _selects_packages(selection.extra_cargo_args) and not _has_workspace(
        selection.extra_cargo_args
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


#: Cargo flags whose value is the next token.
_VALUE_TAKING_FLAGS = frozenset(
    {
        "-p",
        "--package",
        "--exclude",
        "--features",
        "-F",
        "--exclude-from-test",
        "--exclude-from-report",
        "--ignore-filename-regex",
        "--output-path",
        "--output-dir",
        "--manifest-path",
        "--target",
        "--target-dir",
        "--profile",
        "--config",
        "--jobs",
        "-j",
        "--bin",
        "--test",
        "--example",
        "--bench",
        "--color",
        "--message-format",
    }
)
#: Flags the auxiliary runners accept, with their value in the next token.
_VALUE_FLAGS = frozenset(
    {"-p", "--package", "--exclude", "--features", "-F", "--exclude-from-test"}
)
#: Flags the auxiliary runners accept as a single token.
_FLAG_TOKENS = frozenset(
    {"--all", "--all-features", "--no-default-features", "--workspace"}
)
#: Flags whose meaning the auxiliary runners express differently.
_TRANSLATED_FLAGS = {"--all": "--workspace", "--exclude-from-test": "--exclude"}
#: ``-F<features>`` attaches its value as a suffix.
_SHORT_FEATURE_PREFIX = "-F"
#: A forwardable flag with its value attached by ``=`` or as a suffix.
_ATTACHED_FLAG = re.compile(r"^(?:--(?:package|exclude|features)=|-p.+|-F.+)")


def _iter_cargo_tokens(
    args: cabc.Sequence[str],
) -> typ.Iterator[tuple[str, str | None]]:
    """Yield ``(arg, value)`` pairs, pairing a value-taking flag with its value."""
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg in _VALUE_TAKING_FLAGS and index < len(args):
            yield arg, args[index]
            index += 1
        else:
            yield arg, None


def _translated_flag(arg: str) -> str:
    """Return the flag the auxiliary runners should receive for *arg*."""
    return _TRANSLATED_FLAGS.get(arg, arg)


def _is_short_feature(arg: str) -> bool:
    """Return whether *arg* is ``-F`` with an attached feature list."""
    return arg.startswith(_SHORT_FEATURE_PREFIX) and arg != _SHORT_FEATURE_PREFIX


def _is_attached_flag(arg: str) -> bool:
    """Return whether *arg* is a forwardable flag with its value attached."""
    return _ATTACHED_FLAG.match(arg) is not None


def _selects_packages(args: cabc.Sequence[str]) -> bool:
    """Return whether Cargo arguments select packages explicitly.

    Option values are paired with their flags first, so a value that merely
    starts with ``-p`` is not mistaken for a selector.
    """
    return any(
        arg == "--package" or arg.startswith(("--package=", "-p"))
        for arg, _value in _iter_cargo_tokens(args)
    )


def _has_workspace(args: cabc.Sequence[str]) -> bool:
    """Return whether Cargo arguments already carry a workspace selector."""
    return any(
        arg in ("--workspace", "--all") for arg, _value in _iter_cargo_tokens(args)
    )


def compatible_cargo_args(args: cabc.Sequence[str]) -> list[str]:
    """Return the Cargo arguments the auxiliary runners can also accept.

    The build-only warm-up and the doctest run use plain ``cargo
    nextest``/``cargo test``, which understand package selection and feature
    flags but not ``cargo llvm-cov``'s report-only options. An omitted
    value-taking option consumes its value without forwarding it.
    ``--exclude-from-test`` becomes Cargo's ``--exclude`` because both
    auxiliary runs execute test targets, and ``--all`` becomes ``--workspace``
    so the generated command never carries both aliases.
    """
    selected: list[str] = []
    for arg, value in _iter_cargo_tokens(args):
        if arg.startswith("--exclude-from-test="):
            selected += ["--exclude", arg.partition("=")[2]]
        elif arg in _VALUE_FLAGS and value is not None:
            selected += [_translated_flag(arg), value]
        elif arg in _FLAG_TOKENS:
            selected.append(_translated_flag(arg))
        elif _is_attached_flag(arg):
            selected.append(arg)
    return selected


@dataclasses.dataclass(frozen=True, slots=True)
class FeatureOverrides:
    """Feature flags parsed from the caller's extra Cargo arguments."""

    features: tuple[str, ...]
    all_features: bool
    no_default_features: bool


def _feature_value(arg: str, value: str | None) -> str | None:
    """Return the feature list *arg* carries, if it is a feature flag."""
    if arg == "--features" and value is not None:
        return value
    if arg.startswith("--features="):
        return arg.partition("=")[2]
    if arg == "-F" and value is not None:
        return value
    if _is_short_feature(arg):
        return arg[2:]
    return None


def extra_feature_overrides(args: cabc.Sequence[str]) -> FeatureOverrides:
    """Return the feature selections stated by extra Cargo arguments."""
    features: list[str] = []
    all_features = False
    no_default_features = False
    for arg, value in _iter_cargo_tokens(args):
        feature = _feature_value(arg, value)
        if feature is not None:
            features.append(feature)
        elif arg == "--all-features":
            all_features = True
        elif arg == "--no-default-features":
            no_default_features = True
    return FeatureOverrides(tuple(features), all_features, no_default_features)


def feature_diagnostics(
    selection: FeatureSelection,
) -> tuple[str | None, str | None]:
    """Return the diagnostics for the effective feature selection.

    Feature flags may arrive through the dedicated inputs or through
    ``extra-cargo-args``; both paths are combined so a contradictory selection
    is rejected wherever it was stated.
    """
    overrides = extra_feature_overrides(selection.extra_cargo_args)
    features = ", ".join(
        part for part in (selection.features, *overrides.features) if part.strip()
    )
    return feature_selection_diagnostics(
        features,
        with_default=selection.with_default and not overrides.no_default_features,
        all_features=selection.all_features or overrides.all_features,
    )
