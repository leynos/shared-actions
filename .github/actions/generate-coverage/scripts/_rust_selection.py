"""Resolve the raw inputs of ``run_rust`` into the selections a run acts on.

The Typer options and the ``INPUT_*`` environment both reach the run, and a CLI
value wins over the environment. These resolvers are functions of their
arguments (the environment is passed in), so each can be exercised with an
explicit mapping. ``run_rust`` re-exports every name here.
"""

from __future__ import annotations

import dataclasses
import os
import shlex
import typing as typ
from pathlib import Path

import typer
from common import _env_bool, _required_env

if typ.TYPE_CHECKING:  # pragma: no cover - imported for annotations only
    import collections.abc as cabc


def _resolve_output_path(output_path: Path, lang: str) -> Path:
    """Return the effective output path, adjusted for mixed-language projects."""
    if lang == "mixed":
        return output_path.with_name(f"{output_path.stem}.rust{output_path.suffix}")
    return output_path


def _resolve_bool_input(
    value: bool | None,  # noqa: FBT001
    envvar: str,
    *,
    default: bool,
    env: cabc.Mapping[str, str],
) -> bool:
    """Return *value* directly when set; otherwise read *envvar* from *env*."""
    if value is not None:
        return value
    return _env_bool(envvar, default=default, env=env)


def _parse_extra_cargo_args(raw: str) -> list[str]:
    """Split caller-supplied Cargo arguments using shell quoting rules."""
    try:
        args = shlex.split(raw)
    except ValueError as exc:
        msg = f"Invalid extra-cargo-args value: {exc}"
        raise ValueError(msg) from exc
    if "--" in args:
        msg = "Invalid extra-cargo-args value: bare '--' is reserved by the action"
        raise ValueError(msg)
    return args


def _resolve_string_input(
    value: str | None, envvar: str, env: cabc.Mapping[str, str]
) -> str:
    """Resolve a CLI string with an environment-variable fallback."""
    if value is not None:
        return value
    return env.get(envvar, "")


def _resolve_manifest_path(
    manifest_path: Path | None, env: cabc.Mapping[str, str] | None = None
) -> Path:
    """Resolve the manifest path from the explicit value or environment."""
    if manifest_path is not None:
        return manifest_path
    source = os.environ if env is None else env
    detected = source.get("DETECTED_CARGO_MANIFEST", "").strip()
    return Path(detected or "Cargo.toml")


def _parse_extra_cargo_args_or_exit(raw: str) -> list[str]:
    """Parse extra Cargo arguments or exit with a configuration error."""
    try:
        return _parse_extra_cargo_args(raw)
    except ValueError as exc:
        typer.echo(f"::error::{exc}", err=True)
        raise typer.Exit(2) from exc


@dataclasses.dataclass(frozen=True, slots=True)
class _RawInputs:
    """Inputs exactly as the CLI received them, before environment fallbacks.

    ``main`` is the only place these arrive as loose parameters, because Typer
    builds the option list from its signature. Bundling them here lets each
    resolver take one argument and stay small enough to read at a glance.
    """

    output_path: Path | None
    features: str | None
    with_default: bool | None
    use_nextest: bool | None
    lang: str | None
    fmt: str | None
    manifest_path: Path | None
    github_output: Path | None
    cucumber_rs_features: str | None
    cucumber_rs_args: str | None
    extra_cargo_args: str | None
    with_cucumber_rs: bool | None
    all_features: bool | None
    all_targets: bool | None
    doctests: bool | None
    allow_no_tests: bool | None
    baseline_file: Path | None
    build_only: bool | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class CoverageTargets:
    """Where the run reads its manifest and writes its results."""

    out: Path
    lang: str
    fmt: str
    manifest_path: Path
    github_output: Path
    baseline_file: Path | None


@dataclasses.dataclass(frozen=True, slots=True)
class FeatureSelection:
    """What the run builds and executes."""

    features: str
    with_default: bool
    use_nextest: bool
    all_features: bool
    all_targets: bool
    doctests: bool
    allow_no_tests: bool
    extra_cargo_args: tuple[str, ...] = ()
    build_only: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class CucumberSelection:
    """Whether and how to fold cucumber.rs scenarios into the report."""

    enabled: bool
    features: str
    args: str

    @property
    def requested(self) -> bool:
        """Return whether a cucumber run was both enabled and given features."""
        return self.enabled and bool(self.features)


def _resolve_targets(raw: _RawInputs, env: cabc.Mapping[str, str]) -> CoverageTargets:
    """Resolve paths and formats, falling back to *env* for unset inputs.

    ``env`` is passed in rather than read here, so the resolution is a function
    of its arguments alone and a caller can supply an explicit mapping.
    """
    lang = raw.lang or _required_env("DETECTED_LANG", env)
    output_path = raw.output_path or Path(_required_env("INPUT_OUTPUT_PATH", env))
    manifest_path = _resolve_manifest_path(raw.manifest_path, env)
    return CoverageTargets(
        out=_resolve_output_path(output_path, lang),
        lang=lang,
        fmt=raw.fmt or _required_env("DETECTED_FMT", env),
        manifest_path=manifest_path,
        github_output=raw.github_output or Path(_required_env("GITHUB_OUTPUT", env)),
        baseline_file=raw.baseline_file,
    )


def _resolve_features(raw: _RawInputs, env: cabc.Mapping[str, str]) -> FeatureSelection:
    """Resolve the feature and target selection from inputs and *env*."""
    extra_cargo_args = _resolve_string_input(
        raw.extra_cargo_args, "INPUT_EXTRA_CARGO_ARGS", env
    )

    return FeatureSelection(
        features=_resolve_string_input(raw.features, "INPUT_FEATURES", env),
        with_default=_resolve_bool_input(
            raw.with_default, "INPUT_WITH_DEFAULT_FEATURES", default=True, env=env
        ),
        use_nextest=_resolve_bool_input(
            raw.use_nextest, "INPUT_USE_CARGO_NEXTEST", default=True, env=env
        ),
        all_features=_resolve_bool_input(
            raw.all_features, "INPUT_ALL_FEATURES", default=False, env=env
        ),
        all_targets=_resolve_bool_input(
            raw.all_targets, "INPUT_ALL_TARGETS", default=False, env=env
        ),
        doctests=_resolve_bool_input(
            raw.doctests, "INPUT_DOCTESTS", default=False, env=env
        ),
        allow_no_tests=_resolve_bool_input(
            raw.allow_no_tests, "INPUT_ALLOW_NO_TESTS", default=False, env=env
        ),
        extra_cargo_args=tuple(_parse_extra_cargo_args_or_exit(extra_cargo_args)),
        build_only=_resolve_bool_input(
            raw.build_only, "INPUT_BUILD_ONLY", default=False, env=env
        ),
    )


def _resolve_cucumber(
    raw: _RawInputs, env: cabc.Mapping[str, str]
) -> CucumberSelection:
    """Resolve the cucumber.rs selection from inputs and *env*."""
    return CucumberSelection(
        enabled=_resolve_bool_input(
            raw.with_cucumber_rs, "INPUT_WITH_CUCUMBER_RS", default=False, env=env
        ),
        features=_resolve_string_input(
            raw.cucumber_rs_features, "INPUT_CUCUMBER_RS_FEATURES", env
        ),
        args=_resolve_string_input(raw.cucumber_rs_args, "INPUT_CUCUMBER_RS_ARGS", env),
    )
