#!/usr/bin/env -S uv run python
# /// script
# requires-python = ">=3.13"
# dependencies = ["cyclopts>=3.24,<4.0", "plumbum>=1.8,<3.0"]
# ///

"""Run mutmut for a Python project and post the job summary.

Runs mutation testing with `mutmut <https://mutmut.readthedocs.io/>`_ in
the caller's uv-managed project, optionally scoped to recently changed
files, then parses ``mutmut results --all true`` into outcome counts and
a survivors table appended to ``GITHUB_STEP_SUMMARY``.

Behavioural notes (validated empirically against mutmut 3.6.0 and 3.10.0)
---------------------------------------------------------------
- ``mutmut run`` exits 0 even when mutants survive, so no exit-code
  masking is needed; a failing baseline exits non-zero and fails the
  step naturally.
- Positional run arguments are mutant-name globs in module-path form
  (file paths are rejected), so changed files are translated to module
  globs: ``src/pkg/mod.py`` becomes ``pkg.mod.*``. The caller's mutmut
  ``source_paths``, ``only_mutate``, and ``do_not_mutate`` settings define
  which files are mutable; a scope with no matching files short-circuits
  to a graceful no-op rather than aborting mutmut with an empty filter.
- The reusable workflow's ``INPUT_*`` variables configure this script but
  are stripped from the environment before ``mutmut run``, so they cannot
  leak into the mutated project's in-process pytest baseline.
- Results live in per-source ``.meta`` files under ``mutants/``; the
  parseable interface is ``mutmut results --all true``, which prints
  ``name: status`` lines.

The caller must be a uv-managed project with mutmut configured in
``pyproject.toml`` or ``setup.cfg``. Mutmut path filters constrain changed-file
globs to modules the caller has configured as mutable.

Environment Variables
---------------------
INPUT_FILES : str, optional
    Space-separated changed Python files; empty means a full run.
INPUT_MUTMUT_VERSION : str, optional
    mutmut version to inject via ``uv run --with``. Default: ``3.10.0``.
INPUT_MODULE_PREFIX_STRIP : str, optional
    Path prefix stripped before module translation. Default: ``src/``.
INPUT_EXTRA_ARGS : str, optional
    Extra ``mutmut run`` arguments (shell-lexed).
INPUT_RESULTS_FILE : str, optional
    File receiving the raw results listing (artefact material).
    Default: ``mutation-mutmut-results.txt``.
GITHUB_STEP_SUMMARY : str
    Path of the job-summary file.

Usage
-----
As a workflow step::

    - run: uv run --script workflow_scripts/mutation_run_mutmut.py
      env:
        INPUT_FILES: ${{ steps.detect.outputs.root_files }}
"""

from __future__ import annotations

import collections
import configparser
import dataclasses
import fnmatch
import json
import os
import shlex
import sys
import time
import tomllib
import typing as typ
from pathlib import Path, PurePosixPath

from cyclopts import App, Parameter
from plumbum import local
from plumbum.commands.modifiers import TEE

if typ.TYPE_CHECKING:
    import collections.abc as cabc

if __package__:
    from .mutation_seed_tree import seed_tree
    from .output import emit, fail
else:
    from mutation_seed_tree import seed_tree  # type: ignore[import-not-found,no-redef]
    from output import emit, fail  # type: ignore[import-not-found,no-redef]

app = App()

#: Prefix of the workflow-input environment variables. mutmut runs the
#: caller's test suite in-process as its baseline, inheriting this
#: process's environment; leaving ``INPUT_*`` set would let workflow
#: inputs (for example ``INPUT_MODULE_PREFIX_STRIP``) leak into the
#: mutated project's tests, so they are stripped before ``mutmut run``.
WORKFLOW_INPUT_ENV_PREFIX = "INPUT_"

#: Statuses that indicate the suite failed to kill a runnable mutant.
SURVIVOR_STATUSES: frozenset[str] = frozenset({"survived", "no tests"})

#: What mutmut raises when the module globs select no mutant at all.
NOTHING_MATCHES = "Filtered for specific mutants, but nothing matches"

#: Returned by the runner for that case; no process exit status is negative here.
NOTHING_MATCHED = -1000


@dataclasses.dataclass(frozen=True, slots=True)
class MutantResult:
    """One mutant's outcome from ``mutmut results --all true``.

    Attributes
    ----------
    name : str
        Fully qualified mutant name
        (``pkg.mod.x_func__mutmut_N``).
    status : str
        Outcome status (``killed``, ``survived``, ``no tests``, ...).
    """

    name: str
    status: str


class _MutmutConfigurationError(ValueError):
    """Invalid mutmut configuration value."""

    def __init__(self, setting: str, reason: str) -> None:
        """Build an error message for one invalid setting."""
        message = f"mutmut {setting} {reason}"
        super().__init__(message)


class _MutmutConfigurationTypeError(TypeError):
    """Mutmut configuration value has the wrong type."""

    def __init__(self, setting: str, reason: str) -> None:
        """Build an error message for one wrongly typed setting."""
        message = f"mutmut {setting} {reason}"
        super().__init__(message)


@dataclasses.dataclass(frozen=True, slots=True)
class MutmutScope:
    """Resolved mutmut source and exclusion patterns.

    Parameters
    ----------
    source_paths : tuple[str, ...]
        Non-empty path patterns that define the caller's mutable source.
    only_mutate : tuple[str, ...], optional
        Additional patterns that narrow ``source_paths``.
    do_not_mutate : tuple[str, ...], optional
        Patterns excluded from the configured mutable source.
    """

    source_paths: tuple[str, ...]
    only_mutate: tuple[str, ...] = ()
    do_not_mutate: tuple[str, ...] = ()


def _clean_mutmut_patterns(values: cabc.Iterable[str]) -> tuple[str, ...]:
    """Trim blank entries from mutmut path patterns."""
    patterns: list[str] = []
    for value in values:
        pattern = value.strip()
        if pattern:
            patterns.append(pattern)
    return tuple(patterns)


def _patterns_from_list(values: list[object], setting: str) -> tuple[str, ...]:
    """Validate and normalize an array-valued mutmut setting."""
    patterns: list[str] = []
    for value in values:
        match value:
            case str() as pattern:
                patterns.append(pattern)
            case _:
                error = _MutmutConfigurationTypeError(
                    setting, "must contain only strings"
                )
                raise error
    return _clean_mutmut_patterns(patterns)


def _patterns_from_setting(value: object, setting: str) -> tuple[str, ...]:
    """Normalize one mutmut path-list setting."""
    match value:
        case None:
            return ()
        case str() as patterns:
            return _clean_mutmut_patterns(patterns.splitlines())
        case list() as patterns:
            return _patterns_from_list(patterns, setting)
        case _:
            error = _MutmutConfigurationTypeError(
                setting, "must be a string or an array of strings"
            )
            raise error


def _pyproject_mutmut_settings(
    project_root: Path,
) -> dict[str, object] | None:
    """Read the caller's ``[tool.mutmut]`` table from ``pyproject.toml``."""
    pyproject = project_root / "pyproject.toml"
    if not pyproject.is_file():
        return None

    pyproject_data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    tool_data = pyproject_data.get("tool", {})
    match tool_data:
        case dict():
            mutmut_data = tool_data.get("mutmut")
        case _:
            error = _MutmutConfigurationTypeError(
                "pyproject.toml [tool]", "must be a table"
            )
            raise error
    match mutmut_data:
        case None:
            return None
        case dict():
            return typ.cast("dict[str, object]", mutmut_data)
        case _:
            error = _MutmutConfigurationTypeError(
                "pyproject.toml [tool.mutmut]", "must be a table"
            )
            raise error


def _setup_cfg_mutmut_settings(
    project_root: Path,
) -> dict[str, object] | None:
    """Read the caller's ``[mutmut]`` section from ``setup.cfg``."""
    setup_cfg = project_root / "setup.cfg"
    if not setup_cfg.is_file():
        return None

    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(setup_cfg.read_text(encoding="utf-8"), source=str(setup_cfg))
    if not parser.has_section("mutmut"):
        return None
    return dict(parser.items("mutmut"))


def _load_mutmut_settings(project_root: Path) -> dict[str, object]:
    """Load mutmut settings, preferring ``pyproject.toml``."""
    settings = _pyproject_mutmut_settings(project_root)
    if settings is None:
        settings = _setup_cfg_mutmut_settings(project_root)
    if settings is None:
        error = _MutmutConfigurationError("configuration", "must define source_paths")
        raise error
    return settings


def _scope_from_settings(settings: dict[str, object]) -> MutmutScope:
    """Build a validated mutmut scope from its path settings."""
    source_paths = _patterns_from_setting(settings.get("source_paths"), "source_paths")
    if not source_paths:
        error = _MutmutConfigurationError(
            "source_paths", "must contain at least one path"
        )
        raise error
    return MutmutScope(
        source_paths=source_paths,
        only_mutate=_patterns_from_setting(settings.get("only_mutate"), "only_mutate"),
        do_not_mutate=_patterns_from_setting(
            settings.get("do_not_mutate"), "do_not_mutate"
        ),
    )


def _load_mutmut_scope(project_root: Path) -> MutmutScope:
    """Load and validate the caller's mutmut path filters."""
    return _scope_from_settings(_load_mutmut_settings(project_root))


def _matches_mutmut_pattern(path: PurePosixPath, pattern: str) -> bool:
    """Match a path against one mutmut path or glob pattern."""
    normalized = pattern.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if normalized in {"", "."}:
        return True

    path_text = path.as_posix()
    if fnmatch.fnmatchcase(path_text, normalized):
        return True

    directory = normalized.rstrip("/")
    if not any(character in directory for character in "*?["):
        return path_text == directory or path_text.startswith(f"{directory}/")
    return False


def _is_mutable_source_file(path: PurePosixPath, scope: MutmutScope) -> bool:
    """Return whether mutmut's configured path filters include ``path``."""
    in_source_paths = any(
        _matches_mutmut_pattern(path, pattern) for pattern in scope.source_paths
    )
    if not in_source_paths:
        return False
    if scope.only_mutate and not any(
        _matches_mutmut_pattern(path, pattern) for pattern in scope.only_mutate
    ):
        return False
    return not any(
        _matches_mutmut_pattern(path, pattern) for pattern in scope.do_not_mutate
    )


def _module_glob_for(name: str, prefix_strip: str, scope: MutmutScope) -> str | None:
    """Translate one configured mutable Python file into a mutant glob."""
    path = PurePosixPath(name)
    if path.suffix != ".py":
        return None
    if not _is_mutable_source_file(path, scope):
        return None
    stripped_base = PurePosixPath(prefix_strip.rstrip("/")) if prefix_strip else None
    if stripped_base is not None and path.is_relative_to(stripped_base):
        path = path.relative_to(stripped_base)
    parts = list(path.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    if not parts:
        return None
    return ".".join(parts) + ".*"


def files_to_module_globs(
    files: str, prefix_strip: str, scope: MutmutScope
) -> list[str]:
    """Translate changed Python files into mutmut mutant-name globs.

    mutmut 3.x rejects file paths as run arguments; scoping uses mutant
    names in module-path form instead.

    Parameters
    ----------
    files : str
        Space-separated file paths.
    prefix_strip : str
        Path prefix (e.g. ``src/``) removed before translation.
    scope : MutmutScope
        The caller's ``source_paths``, ``only_mutate``, and ``do_not_mutate``
        settings.

    Returns
    -------
    list[str]
        De-duplicated module globs such as ``pkg.mod.*``; ``__init__.py``
        maps to its package. Non-Python paths are ignored.
    """
    globs = (_module_glob_for(name, prefix_strip, scope) for name in files.split())
    return list(dict.fromkeys(glob for glob in globs if glob is not None))


def _parse_result_line(line: str) -> MutantResult | None:
    """Parse one output line into a mutant result, or None for noise.

    A result line has the form ``name: status`` where ``name`` is a
    space-free mutant name containing the ``__mutmut_`` marker; anything
    else (warnings, blank lines, progress output) is noise.
    """
    # Result lines carry one delimiter, so partition and rpartition are equivalent.
    split_result = line.partition  # pragma: no mutate
    name, separator, status = split_result(": ")
    if not separator:
        return None
    is_mutant_name = " " not in name and "__mutmut_" in name
    if not is_mutant_name:
        return None
    return MutantResult(name=name, status=status.strip())


def parse_results(text: str) -> list[MutantResult]:
    """Parse ``mutmut results --all true`` output into mutant results.

    Parameters
    ----------
    text : str
        Raw command output; result lines have the form
        ``    name: status``.

    Returns
    -------
    list[MutantResult]
        Parsed results, in output order. Lines that do not look like
        mutant results (warnings, blank lines) are ignored.
    """
    parsed = (_parse_result_line(raw_line.strip()) for raw_line in text.splitlines())
    return [result for result in parsed if result is not None]


def count_statuses(results: list[MutantResult]) -> dict[str, int]:
    """Count results per status, preserving first-seen order.

    Parameters
    ----------
    results : list[MutantResult]
        Parsed mutant results, as produced by ``parse_results``.

    Returns
    -------
    dict[str, int]
        Mapping of status name (``killed``, ``survived``, ...) to the
        number of mutants with that status, keyed in first-seen order.
    """
    counts: collections.Counter[str] = collections.Counter()
    for result in results:
        counts[result.status] += 1
    return dict(counts)


def _render_survivor_table(survivors: list[MutantResult]) -> list[str]:
    """Render the surviving-mutants table lines (empty when none)."""
    if not survivors:
        return []
    header = [
        "### Surviving mutants",
        "",
        "Inspect a survivor with `uv run mutmut show <name>`.",
        "",
        "| Mutant | Status |",
        "| ------ | ------ |",
    ]
    rows = [f"| `{r.name}` | {r.status} |" for r in survivors]
    return [*header, *rows, ""]


def render_summary(results: list[MutantResult]) -> str:
    """Render mutmut results as job-summary Markdown.

    Parameters
    ----------
    results : list[MutantResult]
        Parsed mutant results, as produced by ``parse_results``.

    Returns
    -------
    str
        Markdown with per-status counts and, where mutants survived or
        lacked covering tests, a table naming each such mutant. When
        ``results`` is empty, an explanatory message is returned
        instead.
    """
    lines = ["## Mutation testing results (mutmut)", ""]
    if not results:
        return "\n".join((*lines, "No mutants were tested.", ""))
    counts = count_statuses(results)
    lines.extend(f"- **{status}:** {count}" for status, count in sorted(counts.items()))
    lines.append("")
    survivors = [r for r in results if r.status in SURVIVOR_STATUSES]
    lines.extend(_render_survivor_table(survivors))
    return "\n".join(lines)


def _mutmut_command(version: str) -> list[str]:
    """Return the uv argument list prefix for a pinned mutmut."""
    return ["run", "--with", f"mutmut=={version}", "mutmut"]


def _mutation_child_environment(environ: cabc.Mapping[str, str]) -> dict[str, str]:
    """Copy an environment without reusable-workflow input variables."""
    return {
        name: value
        for name, value in environ.items()
        if not name.startswith(WORKFLOW_INPUT_ENV_PREFIX)
    }


def _run_mutation_process(command: list[str], env: dict[str, str]) -> int:
    """Run a command with an explicit child environment."""
    arguments = ["-i", *(f"{name}={value}" for name, value in env.items()), *command]
    # TEE streams the child's output and keeps a copy to read the message from.
    command_line = local["env"][arguments]
    code, stdout, stderr = command_line & TEE(retcode=None)  # pragma: no mutate
    if code != 0 and NOTHING_MATCHES in f"{stdout}{stderr}":
        return NOTHING_MATCHED
    return code


def _mutants_dir(project_root: Path) -> str:
    """Return the configured sandbox directory, ``mutants`` by default."""
    try:
        configured = _load_mutmut_settings(project_root).get("mutants_dir")
    except (configparser.Error, OSError, TypeError, ValueError) as error:
        # mutmut reports the configuration error itself when it starts.
        print(f"::warning::could not read mutants_dir, using 'mutants': {error}")
        return "mutants"
    return configured if isinstance(configured, str) and configured else "mutants"


def _seed_sandbox(project_root: Path) -> None:
    """Give mutmut's sandbox every tracked file before mutmut starts."""
    mutants_dir = _mutants_dir(project_root)
    seeded = seed_tree(project_root, project_root / mutants_dir, mutants_dir)
    emit("mutation_mutmut_seeded_files", seeded)


def _run_mutation_testing(
    globs: list[str],
    mutmut_version: str,
    extra_args: str,
    *,
    runner: typ.Callable[[list[str], dict[str, str]], int] | None = None,
    nothing_expected: typ.Callable[[], bool] = lambda: False,
) -> bool:
    """Run ``mutmut run``, propagating any non-zero exit code.

    Returns ``False``, without failing, when the globs select no mutant and
    *nothing_expected* confirms that there is none to select; ``True`` when
    there are results to publish.

    mutmut exits 0 even when mutants survive, so a non-zero code means a
    failing baseline or a usage error; the step fails with mutmut's own
    exit code.
    """
    run_arguments = [
        *_mutmut_command(mutmut_version),
        "run",
        *shlex.split(extra_args),
        *globs,
    ]
    emit("mutation_mutmut_command", ["uv", *run_arguments])
    # mutmut runs the caller's tests in-process as its baseline, so filter a
    # child-only copy without changing the runner's environment.
    child_env = _mutation_child_environment(os.environ)
    process_runner = _run_mutation_process if runner is None else runner
    started_at = time.perf_counter()
    try:
        code = process_runner(["uv", *run_arguments], child_env)
    except Exception:
        emit("mutation_mutmut_outcome", "failed")
        raise
    finally:
        emit(
            "mutation_mutmut_run_duration_seconds",
            round(time.perf_counter() - started_at, 3),
        )
    if code == NOTHING_MATCHED and nothing_expected():
        emit("mutation_mutmut_outcome", "skipped_nothing_to_mutate")
        print(
            "::notice::the changed files hold nothing to mutate; "
            "the filters do select mutants elsewhere"
        )
        return False
    code = 1 if code == NOTHING_MATCHED else code
    emit("mutation_mutmut_outcome", "completed" if code == 0 else "failed")
    emit("mutation_mutmut_exit_code", code)
    if code != 0:
        emit(
            "mutation_mutmut_error",
            f"mutmut run failed with exit code {code} (failing baseline?)",
            stream=sys.stderr,
        )
        raise SystemExit(code)
    return True


def _has_mutants(meta: Path) -> bool:
    """Say whether mutmut's metadata records any mutant."""
    return bool(json.loads(meta.read_text(encoding="utf-8")).get("exit_code_by_key"))


def _holds_nothing_to_mutate(
    mutants_dir: Path, files: list[str], since: float = 0.0
) -> bool:
    """Say whether an empty selection of *files* is expected.

    mutmut writes a ``.meta`` file for every source it walks. Each changed
    file must have been walked and hold no mutant, and the tree must have
    mutants somewhere, or the filters are wrong. Metadata older than *since*
    is left over from an earlier run and says nothing about this one.
    """
    fresh = {
        meta for meta in mutants_dir.rglob("*.py.meta") if meta.stat().st_mtime >= since
    }
    changed = [mutants_dir / f"{name}.meta" for name in files]
    if not all(meta in fresh and not _has_mutants(meta) for meta in changed):
        return False
    return any(_has_mutants(meta) for meta in fresh)


def _is_built(project_root: Path) -> bool:
    """Say whether uv builds and installs the project itself."""
    try:
        text = (project_root / "pyproject.toml").read_text(encoding="utf-8")
        document = tomllib.loads(text)
    except (OSError, ValueError) as error:
        print(f"::warning::could not read pyproject.toml, not syncing first: {error}")
        return False
    packaged = document.get("tool", {}).get("uv", {}).get("package")
    return bool(packaged) if packaged is not None else "build-system" in document


def _sync_project(mutmut_version: str) -> None:
    """Install the project before the sandbox exists.

    A flat-layout project built with ``mutants/`` beside it fails with
    "Multiple top-level packages discovered". A failure here is left for
    ``mutmut run`` to report.
    """
    command = local["uv"][
        "run", "--with", f"mutmut=={mutmut_version}", "python", "-c", "pass"
    ]
    bound = command.with_env(**_mutation_child_environment(os.environ))
    status, _, stderr = bound.run(retcode=None)
    if status != 0:
        cause = (stderr.strip().splitlines() or ["no output"])[-1]
        print(f"::warning::uv could not sync the project (exit {status}): {cause}")


def _run_in_seeded_sandbox(
    globs: list[str], changed: list[str], mutmut_version: str, extra_args: str
) -> bool:
    """Seed the sandbox and run mutmut, saying whether there are results."""
    project_root = Path.cwd()
    if _is_built(project_root):
        _sync_project(mutmut_version)
    _seed_sandbox(project_root)
    # A second's grace for file systems that round modification times down.
    started = time.time() - 1
    return _run_mutation_testing(
        globs,
        mutmut_version,
        extra_args,
        nothing_expected=lambda: _holds_nothing_to_mutate(
            project_root / _mutants_dir(project_root), changed, started
        ),
    )


def _open_utf8_file(path: str, mode: str) -> typ.TextIO:
    """Open a text file with an explicit UTF-8 encoding."""
    # Keep encoding fixed; the mode remains mutable at the call site.
    return Path(path).open(mode, encoding="utf-8")  # pragma: no mutate


NO_SOURCE_SUMMARY = """## Mutation testing results (mutmut)

Skipped: changed files contain no mutable source.
"""


def _write_no_source_summary(summary_path: str) -> None:
    """Note a graceful no-op when no changed file is mutable."""
    with Path(summary_path).open("a", encoding="utf-8") as handle:
        handle.write(NO_SOURCE_SUMMARY)


def _publish_results(mutmut_version: str, results_file: str, summary_path: str) -> None:
    """Capture ``mutmut results``, then write the artefact and summary."""
    results_text = local["uv"][
        *_mutmut_command(mutmut_version), "results", "--all", "true"
    ]()
    # pragma below: encoding is a locale-independent UTF-8 codec alias.
    Path(results_file).write_text(results_text, encoding="utf-8")  # pragma: no mutate
    results = parse_results(results_text)
    with _open_utf8_file(summary_path, "a") as handle:
        handle.write(render_summary(results))
    emit("mutation_mutmut_counts", count_statuses(results))


@app.default
def main(
    *,
    files: typ.Annotated[str, Parameter(env_var="INPUT_FILES")] = "",
    mutmut_version: typ.Annotated[
        str, Parameter(env_var="INPUT_MUTMUT_VERSION")
    ] = "3.10.0",
    module_prefix_strip: typ.Annotated[
        str, Parameter(env_var="INPUT_MODULE_PREFIX_STRIP")
    ] = "src/",
    extra_args: typ.Annotated[str, Parameter(env_var="INPUT_EXTRA_ARGS")] = "",
    results_file: typ.Annotated[
        str, Parameter(env_var="INPUT_RESULTS_FILE")
    ] = "mutation-mutmut-results.txt",
) -> None:
    """Run mutmut, then parse and publish its results.

    Parameters
    ----------
    files : str
        Space-separated changed Python files; empty runs everything.
    mutmut_version : str
        mutmut version injected via ``uv run --with``.
    module_prefix_strip : str
        Path prefix stripped before module-glob translation.
    extra_args : str
        Extra ``mutmut run`` arguments (shell-lexed).
    results_file : str
        Destination for the raw results listing.

    Raises
    ------
    SystemExit
        Exits with mutmut's code when ``mutmut run`` fails (failing
        baseline, usage error), and with 1 when ``GITHUB_STEP_SUMMARY``
        is unset or a scoped run's mutmut source configuration cannot be
        loaded.
    """
    summary_env = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_env:
        emit("mutation_mutmut_outcome", "configuration_error")
        fail("GITHUB_STEP_SUMMARY is not set")

    globs: list[str] = []
    if files.strip():
        try:
            scope = _load_mutmut_scope(Path.cwd())
        except (configparser.Error, OSError, TypeError, ValueError) as error:
            emit("mutation_mutmut_outcome", "configuration_error")
            fail(f"Could not load mutmut source configuration: {error}")

        globs = files_to_module_globs(files, module_prefix_strip, scope)
        if not globs:
            emit("mutation_mutmut_outcome", "skipped_no_mutable_source")
            Path(results_file).write_text("", encoding="utf-8")
            _write_no_source_summary(summary_env)
            return

    changed: list[str] = []
    if globs:
        changed = [
            name
            for name in files.split()
            if _module_glob_for(name, module_prefix_strip, scope) is not None
        ]
    if not _run_in_seeded_sandbox(globs, changed, mutmut_version, extra_args):
        Path(results_file).write_text("", encoding="utf-8")
        _write_no_source_summary(summary_env)
        return
    _publish_results(mutmut_version, results_file, summary_env)


if __name__ == "__main__":
    app()
