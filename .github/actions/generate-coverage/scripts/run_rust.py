#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["syspath-hack>=0.4.0,<0.5.0", "plumbum", "typer", "lxml"]
# ///
"""Run Rust coverage using ``cargo llvm-cov`` and optional ``cargo nextest``."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import selectors
import shlex
import subprocess
import threading
import time
import typing as typ
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import _cargo_runner
import _coverage_command
import typer
from _build_only import (
    SHOW_ENV_LEAKS,
    BuildSelection,
    build_command,
    build_environment,
    parse_show_env,
)
from _cargo_runner import _run_cargo
from _cranelift import _CARGO_COVERAGE_ENV_UNSETS, get_cargo_coverage_env
from _rust_commands import (  # noqa: F401 - re-exported for callers and tests
    FeatureOverrides,
    _selects_packages,
    compatible_cargo_args,
    extra_feature_overrides,
    feature_diagnostics,
    feature_selection_args,
    feature_selection_diagnostics,
    get_cargo_coverage_cmd,
)
from _rust_selection import (  # noqa: F401 - re-exported for callers and tests
    CoverageTargets,
    CucumberSelection,
    FeatureSelection,
    _parse_extra_cargo_args,
    _RawInputs,
    _resolve_bool_input,
    _resolve_cucumber,
    _resolve_features,
    _resolve_output_path,
    _resolve_string_input,
    _resolve_targets,
)
from cmd_utils_loader import run_cmd
from coverage_parsers import get_line_coverage_percent_from_lcov
from plumbum.cmd import cargo
from plumbum.commands.processes import ProcessExecutionError
from shared_utils import read_previous_coverage
from windows_standard_streams import _configure_windows_standard_streams_on_windows

if typ.TYPE_CHECKING:  # pragma: no cover - imported for annotations only
    import collections.abc as cabc

_cargo_runner_run_cargo = _run_cargo

try:  # runtime import for graceful fallback
    from lxml import etree
except ImportError as exc:  # pragma: no cover - fail fast if dependency missing
    typer.echo(
        "lxml is required for Cobertura parsing. Install with 'pip install lxml'.",
        err=True,
    )
    raise typer.Exit(1) from exc


NEXTEST_CONFIG_PATH = Path(".config/nextest.toml")
NEXTEST_DEFAULT_CONFIG = """[profile.default]
# Default slow timeout is 180s; nextest sends SIGTERM after the period and
# SIGKILL after the grace-period. The settings integration test binary
# (tests/settings.rs) is capped at 30s.
slow-timeout = { period = "180s", terminate-after = 1, grace-period = "5s" }

# Put a hard ceiling on the whole run.
global-timeout = "10m"
"""


def _run_cargo(
    args: list[str],
    *,
    env_overrides: typ.Mapping[str, str] | None = None,
    env_unsets: typ.Iterable[str] = (),
) -> str:
    """Run ``cargo`` with ``args`` streaming output and return ``stdout``.

    Builds a subprocess environment by copying ``os.environ``, removing every
    key in ``env_unsets``, and — when ``env_overrides`` is not ``None`` —
    merging its entries into that copy (overrides take precedence). The
    resulting environment is passed to the spawned ``cargo`` process, whose
    stdout and stderr are streamed to the current process.

    Parameters
    ----------
    args : list[str]
        Arguments forwarded verbatim to ``cargo``.
    env_overrides : Mapping[str, str] | None, optional
        Extra or replacement environment variables. When ``None`` (the
        default), the environment is inherited unchanged except for any
        ``env_unsets`` removals.
    env_unsets : Iterable[str], optional
        Variable names to remove from the inherited environment before
        ``env_overrides`` are applied. Missing keys are silently ignored.
        Unsets are performed before overrides, so ``env_overrides`` can
        unconditionally set a variable that may or may not have been
        inherited.

    Returns
    -------
    str
        Captured stdout from the ``cargo`` invocation.
    """
    _cargo_runner.cargo = cargo
    _cargo_runner.selectors = selectors
    _cargo_runner.threading = threading
    _cargo_runner.time = time
    typ.cast("typ.Any", _cargo_runner).typer = typer
    return _cargo_runner_run_cargo(
        args,
        env_overrides=env_overrides,
        env_unsets=env_unsets,
    )


def run_doctests(
    targets: CoverageTargets,
    selection: FeatureSelection,
    *,
    cargo_env: cabc.Mapping[str, str],
) -> None:
    """Run the doc tests uninstrumented for the selected packages.

    ``cargo llvm-cov nextest`` cannot execute doc tests, so they are invoked
    as a plain ``cargo test --doc`` afterwards and contribute no coverage.
    ``--all-targets`` is deliberately not forwarded: doc tests are their own
    target kind and the two selections are mutually exclusive. The package
    selection is, so a scoped coverage run does not fail on an excluded
    crate's doctests; report-only options stay with ``cargo llvm-cov``.
    """
    forwarded = compatible_cargo_args(selection.extra_cargo_args)
    args = ["test", "--doc", "--manifest-path", str(targets.manifest_path)]
    if "--workspace" not in forwarded and not _selects_packages(
        selection.extra_cargo_args
    ):
        args.append("--workspace")
    args += forwarded
    args += feature_selection_args(
        selection.features,
        with_default=selection.with_default,
        all_features=selection.all_features,
    )
    _run_cargo(
        args,
        env_overrides=cargo_env,
        env_unsets=_CARGO_COVERAGE_ENV_UNSETS,
    )


def extract_percent(output: str) -> str:
    """Return the coverage percentage extracted from ``output``."""
    match = re.search(
        r"(?:coverage|Coverage).*?([0-9]+(?:\.[0-9]+)?)%",
        output,
        re.MULTILINE | re.IGNORECASE,
    )
    if not match:
        typer.echo("Could not parse coverage percent", err=True)
        raise typer.Exit(1)
    return match[1]


def _format_percent(covered: int, total: int) -> str:
    """Format coverage counts as a two-decimal-place percentage string."""
    pct = Decimal(covered) * Decimal(100) / Decimal(total)
    return str(pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def get_line_coverage_percent_from_cobertura(xml_file: Path) -> str:
    """Return overall line coverage % from a Cobertura XML file."""
    try:
        root = etree.parse(str(xml_file)).getroot()
    except (FileNotFoundError, PermissionError) as exc:
        typer.echo(f"Could not read {xml_file}: {exc}", err=True)
        raise typer.Exit(1) from exc
    except etree.XMLSyntaxError as exc:
        typer.echo(f"Invalid XML in {xml_file}: {exc}", err=True)
        raise typer.Exit(1) from exc

    try:
        total = int(typ.cast("float", root.xpath("count(//class/lines/line)")))
        covered = int(
            typ.cast("float", root.xpath("count(//class/lines/line[@hits>0])"))
        )
    except etree.XPathError as exc:
        typer.echo(f"Malformed Cobertura data: {exc}", err=True)
        raise typer.Exit(1) from exc

    if total == 0:
        try:
            covered = int(
                typ.cast("float", root.xpath("number(/coverage/@lines-covered)"))
            )
            total = int(typ.cast("float", root.xpath("number(/coverage/@lines-valid)")))
        except etree.XPathError as exc:
            typer.echo(f"Cobertura summary missing: {exc}", err=True)
            raise typer.Exit(1) from exc

    if total == 0:
        return "0.00"

    return _format_percent(covered, total)


def _merge_lcov(base: Path, extra: Path) -> None:
    """Merge two lcov files ensuring they end with ``end_of_record``."""
    try:
        base_text = base.read_text()
        extra_text = extra.read_text()
    except (FileNotFoundError, PermissionError) as exc:
        typer.echo(f"Could not read coverage file: {exc}", err=True)
        raise typer.Exit(1) from exc

    if not base_text.rstrip().endswith("end_of_record"):
        typer.echo(f"Malformed lcov data in {base}", err=True)
        raise typer.Exit(1)
    if not extra_text.rstrip().endswith("end_of_record"):
        typer.echo(f"Malformed lcov data in {extra}", err=True)
        raise typer.Exit(1)

    if not base_text.endswith("\n"):
        base_text += "\n"
    if not extra_text.endswith("\n"):
        extra_text += "\n"

    base.write_text(base_text + extra_text)


def run_cucumber_rs_coverage(
    targets: CoverageTargets,
    selection: FeatureSelection,
    cucumber: CucumberSelection,
    *,
    cargo_env: typ.Mapping[str, str],
) -> None:
    """Run cucumber.rs coverage and merge results into ``targets.out``."""
    cucumber_file = targets.out.with_name(
        f"{targets.out.stem}.cucumber{targets.out.suffix}"
    )
    c_args = get_cargo_coverage_cmd(
        dataclasses.replace(targets, out=cucumber_file), selection
    )
    c_args += [
        "--",
        "--test",
        "cucumber",
        "--",
        "cucumber",
        "--features",
        cucumber.features,
    ]
    if cucumber.args:
        c_args += shlex.split(cucumber.args)

    _run_cargo(
        c_args,
        env_overrides=cargo_env,
        env_unsets=_CARGO_COVERAGE_ENV_UNSETS,
    )

    if targets.fmt == "cobertura":
        from plumbum.cmd import uvx

        try:
            cmd = uvx["merge-cobertura", str(targets.out), str(cucumber_file)]
            merged = run_cmd(cmd)
        except (ProcessExecutionError, subprocess.CalledProcessError) as exc:
            retcode = getattr(exc, "retcode", getattr(exc, "returncode", None))
            stderr = getattr(exc, "stderr", "")
            typer.echo(
                f"merge-cobertura failed with code {retcode}: {stderr}",
                err=True,
            )
            raise typer.Exit(code=retcode or 1) from exc
        targets.out.write_text(merged)
    else:
        _merge_lcov(targets.out, cucumber_file)

    cucumber_file.unlink()


@contextlib.contextmanager
def ensure_nextest_config() -> typ.Generator[Path]:
    """Ensure a temporary nextest config exists when none is present."""
    config_path = _resolve_nextest_config_path()
    if config_path.is_file():
        yield config_path
        return

    created_dir = False
    if not config_path.parent.exists():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        created_dir = True

    config_path.write_text(NEXTEST_DEFAULT_CONFIG, encoding="utf-8")
    try:
        yield config_path
    finally:
        with contextlib.suppress(FileNotFoundError):
            config_path.unlink()
        if created_dir:
            with contextlib.suppress(OSError):
                config_path.parent.rmdir()


def _resolve_nextest_config_path() -> Path:
    """Resolve config via NEXTEST_CONFIG, XDG/home, then CWD fallback.

    Order: NEXTEST_CONFIG, XDG_CONFIG_HOME/nextest/config.toml,
    ~/.config/nextest/config.toml, then CWD-relative NEXTEST_CONFIG_PATH
    (.config/nextest.toml).
    """
    env_path = os.getenv("NEXTEST_CONFIG")
    if env_path:
        return Path(env_path).expanduser()

    xdg_home = os.getenv("XDG_CONFIG_HOME")
    if xdg_home:
        candidate = Path(xdg_home).expanduser() / "nextest" / "config.toml"
        if candidate.is_file():
            return candidate

    home_candidate = Path.home() / ".config" / "nextest" / "config.toml"
    if home_candidate.is_file():
        return home_candidate

    return NEXTEST_CONFIG_PATH


def _compute_coverage_percent(fmt: str, out: Path, stdout: str) -> str:
    """Return the coverage percentage for the given output format."""
    if fmt == "lcov":
        return get_line_coverage_percent_from_lcov(out)
    if fmt == "cobertura":
        return get_line_coverage_percent_from_cobertura(out)
    return extract_percent(stdout)


def _report_coverage(
    percent: str,
    previous: str | None,
    github_output: Path,
    out: Path,
) -> None:
    """Echo coverage figures and write them to GITHUB_OUTPUT."""
    typer.echo(f"Current coverage: {percent}%")
    if previous is not None:
        typer.echo(f"Previous coverage: {previous}%")
    with github_output.open("a") as fh:
        fh.write(f"file={out}\n")
        fh.write(f"percent={percent}\n")


def get_build_only_cmd(
    features: str,
    *,
    manifest_path: Path,
    target_dir: Path,
    selection: FeatureSelection,
) -> list[str]:
    """Return the cargo arguments that compile the test binaries and stop.

    ``cargo llvm-cov``'s own ``--no-run`` means "report without running", so
    this uses the underlying runner's flag, over the same target and feature
    selection as ``get_cargo_coverage_cmd``. Package-selection tokens from
    ``extra_cargo_args`` are forwarded so the warm-up compiles the same
    packages as the coverage run; report-only options stay with
    ``cargo llvm-cov``.
    """
    package_args = tuple(compatible_cargo_args(selection.extra_cargo_args))
    return build_command(
        manifest_path,
        target_dir,
        BuildSelection(
            use_nextest=selection.use_nextest,
            all_targets=selection.all_targets,
            feature_args=tuple(
                feature_selection_args(
                    features,
                    with_default=selection.with_default,
                    all_features=selection.all_features,
                )
            ),
            package_args=package_args,
            workspace=not _selects_packages(selection.extra_cargo_args)
            and "--workspace" not in package_args,
        ),
    )


def build_instrumented_tests(
    targets: CoverageTargets, selection: FeatureSelection
) -> None:
    """Compile the instrumented test binaries without running or reporting.

    Uses the environment ``cargo llvm-cov show-env`` prints and the target
    directory ``cargo llvm-cov`` builds in, so the compiler-cache entries it
    writes are the ones a later ``cargo llvm-cov nextest`` run reads.
    """
    # A coverage run honours these overrides and this mode derives its
    # directories from cargo-llvm-cov's defaults, so a build that quietly used
    # other directories would warm nothing. Refuse rather than diverge.
    overridden = sorted(
        name
        for name in (
            "CARGO_LLVM_COV_TARGET_DIR",
            "CARGO_LLVM_COV_BUILD_DIR",
            "CARGO_BUILD_BUILD_DIR",
        )
        if os.environ.get(name)
    )
    if overridden:
        typer.echo(
            f"build-only does not support {', '.join(overridden)}; unset it so the "
            "build shares cargo-llvm-cov's directories",
            err=True,
        )
        raise typer.Exit(1)
    # The manifest is passed so a nested workspace resolves as it does for the
    # coverage run, and the remaining leaking variable is scrubbed from the
    # inherited environment as well as from what is printed.
    printed = parse_show_env(
        _run_cargo(
            ["llvm-cov", "show-env", "--manifest-path", str(targets.manifest_path)],
            env_unsets=tuple(SHOW_ENV_LEAKS),
        )
    )
    try:
        env, target_dir = build_environment(printed, use_nextest=selection.use_nextest)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    env.update(get_cargo_coverage_env(targets.manifest_path))
    args = get_build_only_cmd(
        selection.features,
        manifest_path=targets.manifest_path,
        target_dir=target_dir,
        selection=selection,
    )
    _run_cargo(
        args,
        env_overrides=env,
        env_unsets=(*_CARGO_COVERAGE_ENV_UNSETS, *sorted(SHOW_ENV_LEAKS)),
    )


def _run_optional_cucumber_coverage(
    targets: CoverageTargets,
    selection: FeatureSelection,
    cucumber: CucumberSelection,
    cargo_env: cabc.Mapping[str, str],
) -> None:
    """Run cucumber.rs coverage only when enabled and configured."""
    if cucumber.requested:
        run_cucumber_rs_coverage(targets, selection, cucumber, cargo_env=cargo_env)


def _run_primary_coverage(
    targets: CoverageTargets,
    selection: FeatureSelection,
    cucumber: CucumberSelection,
) -> str:
    """Run the instrumented build, then any cucumber and doc-test runs.

    Returns the captured stdout of the instrumented run, from which the
    percentage is parsed for streamed formats.
    """
    args = get_cargo_coverage_cmd(targets, selection)
    config_context = (
        ensure_nextest_config() if selection.use_nextest else contextlib.nullcontext()
    )
    cargo_env = get_cargo_coverage_env(targets.manifest_path)
    with config_context:
        stdout = _run_cargo(
            args,
            env_overrides=cargo_env,
            env_unsets=_CARGO_COVERAGE_ENV_UNSETS,
        )
        _run_optional_cucumber_coverage(targets, selection, cucumber, cargo_env)
    if selection.doctests:
        run_doctests(targets, selection, cargo_env=cargo_env)
    return stdout


def _produce_report(
    command: str,
    targets: CoverageTargets,
    selection: FeatureSelection,
    cucumber: CucumberSelection,
) -> str:
    """Write the report with the caller's command, or with cargo llvm-cov.

    Returns the captured stdout of the instrumented run, which is empty for a
    caller's command because its percentage is read from the report.
    """
    if command:
        _coverage_command.run_command(command, targets.out, targets.fmt)
        return ""
    return _run_primary_coverage(targets, selection, cucumber)


def _resolve_run(
    raw: _RawInputs, env: cabc.Mapping[str, str]
) -> tuple[CoverageTargets, FeatureSelection, CucumberSelection]:
    """Resolve every record the run needs, rejecting malformed arguments."""
    try:
        targets = _resolve_targets(raw, env)
        selection = _resolve_features(raw, env)
        cucumber = _resolve_cucumber(raw, env)
    except ValueError as exc:
        typer.echo(f"::error::{exc}", err=True)
        raise typer.Exit(2) from exc
    return targets, selection, cucumber


def _check_features(selection: FeatureSelection) -> None:
    """Report on the effective feature selection at the command boundary, or fail.

    ``--all-features`` already enables every feature a list could name, so a
    selection naming both is rejected rather than silently widened: accepting
    it would leave the caller believing a narrower set was measured than the
    one that ran. Flags supplied through ``extra-cargo-args`` count too.
    """
    error, warning = feature_diagnostics(selection)
    if warning is not None:
        typer.echo(warning, err=True)
    if error is not None:
        typer.echo(error, err=True)
        raise typer.Exit(1)


def _publish_run(
    command: str,
    targets: CoverageTargets,
    selection: FeatureSelection,
    cucumber: CucumberSelection,
) -> None:
    """Produce the report and publish its figures for the resolved run."""
    if selection.build_only:
        build_instrumented_tests(targets, selection)
        return
    targets.out.parent.mkdir(parents=True, exist_ok=True)
    stdout = _produce_report(command, targets, selection, cucumber)
    percent = _compute_coverage_percent(targets.fmt, targets.out, stdout)
    previous = read_previous_coverage(targets.baseline_file)
    _report_coverage(percent, previous, targets.github_output, targets.out)


# Typer builds the CLI from this signature, so one option per action input is
# the framework contract rather than a missing argument abstraction (2026-12-09).
# @codescene(disable:"Excess Number of Function Arguments")
def main(
    output_path: typ.Annotated[Path | None, typer.Option()] = None,
    features: typ.Annotated[str | None, typer.Option()] = None,
    *,
    with_default: typ.Annotated[bool | None, typer.Option()] = None,
    use_nextest: typ.Annotated[bool | None, typer.Option()] = None,
    lang: typ.Annotated[str | None, typer.Option()] = None,
    fmt: typ.Annotated[str | None, typer.Option()] = None,
    manifest_path: typ.Annotated[Path | None, typer.Option()] = None,
    github_output: typ.Annotated[Path | None, typer.Option()] = None,
    cucumber_rs_features: typ.Annotated[str | None, typer.Option()] = None,
    cucumber_rs_args: typ.Annotated[str | None, typer.Option()] = None,
    extra_cargo_args: typ.Annotated[str | None, typer.Option()] = None,
    with_cucumber_rs: typ.Annotated[bool | None, typer.Option()] = None,
    all_features: typ.Annotated[bool | None, typer.Option()] = None,
    all_targets: typ.Annotated[bool | None, typer.Option()] = None,
    doctests: typ.Annotated[bool | None, typer.Option()] = None,
    allow_no_tests: typ.Annotated[bool | None, typer.Option()] = None,
    baseline_file: typ.Annotated[Path | None, typer.Option()] = None,
    build_only: typ.Annotated[bool | None, typer.Option()] = None,
) -> None:
    """Run Rust coverage and publish its report and ratchet result.

    Each input resolves from its option, then its ``INPUT_*`` environment variable.

    Parameters
    ----------
    output_path, lang, fmt, github_output : Path or str or None
        Required destinations and formats; missing values fail fast.
    features : str or None
        Cargo features to enable.
    manifest_path : Path or None
        Manifest; falls back to ``DETECTED_CARGO_MANIFEST`` then ``Cargo.toml``.
    cucumber_rs_features, cucumber_rs_args : str or None
        cucumber-rs feature path and runner arguments.
    extra_cargo_args : str or None
        Shell-parsed Cargo arguments for every coverage command.
    with_default, use_nextest, all_features, all_targets, doctests,
    allow_no_tests, with_cucumber_rs, build_only : bool or None
        Boolean selections; see the action inputs for their defaults.
    baseline_file : Path or None
        Previous-coverage baseline.

    Invalid ``extra_cargo_args`` exits with status 2 before Cargo starts.
    """
    raw = _RawInputs(
        output_path=output_path,
        features=features,
        with_default=with_default,
        use_nextest=use_nextest,
        lang=lang,
        fmt=fmt,
        manifest_path=manifest_path,
        github_output=github_output,
        cucumber_rs_features=cucumber_rs_features,
        cucumber_rs_args=cucumber_rs_args,
        extra_cargo_args=extra_cargo_args,
        with_cucumber_rs=with_cucumber_rs,
        all_features=all_features,
        all_targets=all_targets,
        doctests=doctests,
        allow_no_tests=allow_no_tests,
        baseline_file=baseline_file,
        build_only=build_only,
    )
    env: cabc.Mapping[str, str] = os.environ
    targets, selection, cucumber = _resolve_run(raw, env)
    _check_features(selection)
    command = _coverage_command.command_for(env, targets.fmt, selection, cucumber)
    _publish_run(command, targets, selection, cucumber)


if __name__ == "__main__":
    _configure_windows_standard_streams_on_windows()
    typer.run(main)
