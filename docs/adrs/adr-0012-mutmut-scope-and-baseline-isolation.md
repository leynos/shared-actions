# ADR 0012: Scoped mutmut runs use the caller's configured source scope

**Status:** Accepted **Date:** 2026-11-08

## Context

The scheduled mutmut workflow translates changed `*.py` files into mutant-name
globs and passes them to `mutmut run`. mutmut 3.x rejects file paths as run
arguments, and an empty filter aborts with
`AssertionError: Filtered for specific mutants, but nothing matches`. A change
window containing only test edits therefore failed the run instead of scoping
it to nothing.

mutmut also executes the caller's test suite in-process as its baseline, so the
baseline inherits the step environment. The reusable workflow sets `INPUT_*`
variables on the "Run mutation testing" step. A caller that configures
`module-prefix-strip: ""`, as this repository's own caller does, leaked
`INPUT_MODULE_PREFIX_STRIP=""` into baseline tests that read the ambient value,
failing every scheduled run from 2026-07-10.

## Decision

- Scoped runs read the caller's mutmut `source_paths`, `only_mutate`, and
  `do_not_mutate` settings from `pyproject.toml` or `setup.cfg`, validate them,
  and translate only changed files that those filters mark as mutable.
  `source_paths` must contain at least one non-empty path; a missing,
  malformed, or wrongly typed setting fails the step before `uv` runs.
- Scoped runs exclude `conftest.py`, `test_*.py`, `*_test.py`, and files under
  a `test/` or `tests/` directory even when `source_paths` includes them. A
  change window with no remaining mutable source writes an empty results
  artefact and a "changed files contain no mutable source" summary note instead
  of invoking mutmut with an empty filter.
- `mutmut run` receives a copied child environment with every `INPUT_*`
  variable removed. The parent environment is unchanged, so the later
  `mutmut results` call keeps its inputs. The process boundary is injectable
  for tests and emits bounded outcome labels and elapsed seconds without
  recording environment values or file paths.
- `workflow_dispatch` runs keep mutmut's own source selection and do not load
  the changed-file scope helper.

## Consequences

- Callers of scoped runs must declare a valid, non-empty `source_paths`.
  Callers that relied on mutmut's implicit source discovery get a failing
  scheduled run until they add the setting.
- A production module that lives under `test/` or `tests/`, or whose name
  starts with `test_` or ends with `_test`, is not mutated by scoped runs. Such
  a module must be renamed or moved outside conventional test paths to be
  scoped, or mutated through a `workflow_dispatch` run.
- Workflow inputs can configure the script without becoming visible to the
  mutated project's tests, which keeps the baseline environment consistent with
  a local `mutmut run`.

## References

- [shared-actions#369](https://github.com/leynos/shared-actions/issues/369)
- [agent-helper-scripts#74](https://github.com/leynos/agent-helper-scripts/issues/74)
- [PR #374](https://github.com/leynos/shared-actions/pull/374)
- [mutmut workflow guide](../mutation-mutmut-workflow.md)
- [Migration guide](../migrating-to-mutmut-scope-validation.md)
