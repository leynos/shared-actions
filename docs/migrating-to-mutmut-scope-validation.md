# Migrating to validated mutmut source scope

This guide covers changes to the mutmut reusable workflow in the next release.
Scheduled (`schedule`) runs now validate the caller's mutmut configuration and
remove workflow inputs from the baseline environment. A caller that already
declares a valid `source_paths` needs no change.

## What changed

- Scoped runs load `source_paths`, `only_mutate`, and `do_not_mutate` from
  `pyproject.toml` or `setup.cfg`. A missing, empty, malformed, or wrongly
  typed setting fails the run before `uv` starts. Previously the helper did not
  consult these settings.
- The configured filters alone decide which changed files are mutable.
  Test-like names and directories are no longer excluded automatically, so a
  module that `source_paths` includes remains eligible. A change window that
  leaves no mutable source writes an empty results artefact and a summary note
  instead of aborting mutmut with an empty filter.
- Workflow inputs are removed from the environment of `mutmut run`. The
  caller's baseline tests therefore no longer see `INPUT_FILES`,
  `INPUT_MODULE_PREFIX_STRIP`, or the other `INPUT_*` variables.

## When to migrate

Review a scheduled run if its caller:

- omits `source_paths`, relies on mutmut's implicit discovery, or sets it to
  an empty value;
- previously relied on the runner excluding `test/`, `tests/`, `test_*.py`,
  or `*_test.py` automatically and now needs an explicit `do_not_mutate` entry;
- reads `INPUT_*` variables from the baseline test suite on purpose; or
- pins a workflow revision that predates these changes.

A `workflow_dispatch` run without a changed-file window still mutates
everything mutmut selects from `source_paths`; only scoped runs apply the
changed-file filters.

## How to migrate

Declare the mutable source in `pyproject.toml`:

```toml
[tool.mutmut]
source_paths = ["src/"]
pytest_add_cli_args_test_selection = ["tests/"]
runner = "python -m pytest -x -q --no-header -p no:cacheprovider"
```

Use `only_mutate` to narrow that set and `do_not_mutate` for project-specific
exclusions. Patterns match paths, not bare basenames; a plain directory pattern
includes its descendants.

If the caller does not want test modules mutated, list them in `do_not_mutate`;
scoped runs no longer exclude test-like names or directories automatically.

If the baseline suite needs a workflow value, pass it through an ordinary
environment variable that is not prefixed `INPUT_`, or set it from the caller's
project configuration. Do not rely on the runner's workflow inputs.

## Rolling back

Pin the caller to the reusable workflow revision it used before this change. No
project files were rewritten, so no other rollback is required.
