# Mutation testing reusable workflow (mutmut)

Runs scheduled, informational mutation testing for Python repositories with
[`mutmut`](https://mutmut.readthedocs.io/). A change-detection guard makes
quiet days a cheap no-op; scoped runs mutate only modules whose files changed
recently; manual dispatch runs mutate everything. Results are reported in the
job summary and as artefacts. The workflow never gates pull requests.

Set `timeout-minutes` to a whole number from 1 to 300. The workflow rejects
other budgets before installation. The 360-minute job ceiling leaves at least
60 minutes in the budget for setup and reporting together. A step timeout still
permits the upload of available results. A slow setup can consume that margin,
and hard cancellation can prevent the final upload.

## Prerequisites

The caller must be a **uv-managed project** (a `pyproject.toml` that `uv run`
can sync) with mutmut configured:

```toml
[tool.mutmut]
source_paths = ["src/"]
pytest_add_cli_args_test_selection = ["tests/"]
runner = "python -m pytest -x -q --no-header -p no:cacheprovider"
```

mutmut is injected at run time via `uv run --with mutmut==<pin>`, so it must
not be added to the project's own dependencies. pip-only projects are not
supported by this workflow's first release.

`source_paths` must contain at least one path. Scoped runs load and validate
this configuration before deciding that a changed-file window has no mutable
source, so missing or malformed scope settings fail the run. A
`workflow_dispatch` run has no changed-file filters and lets mutmut select all
configured source paths. Callers upgrading from an earlier revision should
follow the [migration guide](migrating-to-mutmut-scope-validation.md).

## Behaviour

- **Scheduled runs** scan commits reachable from `base-ref` within
  `window-hours` and translate changed `*.py` files into mutant-name globs
  (mutmut 3.x rejects file paths as run arguments): with the default
  `module-prefix-strip` of `src/`, `src/pkg/mod.py` scopes the run to
  `pkg.mod.*`. The caller's mutmut `source_paths`, `only_mutate`, and
  `do_not_mutate` settings alone define which changed files can produce globs;
  test-like names and directories are not special-cased, so a module remains
  eligible when the configured scope includes it. A change window containing
  only paths outside that configured scope short-circuits as a no-op with a "no
  mutable source" summary note. When nothing relevant changed, the run writes a
  skip message and finishes in seconds.
- **`workflow_dispatch` runs** bypass the guard and mutate everything
  in `source_paths`. There is no shard fan-out — mutmut has no shard equivalent
  — so size `timeout-minutes` to the suite.
- **Exit codes:** mutmut already exits 0 when mutants survive, so no
  masking is needed; a non-zero `mutmut run` indicates a failing baseline or
  usage error and fails the job.
- **Reports:** the job summary lists per-status counts (killed,
  survived, no tests, timeout, …) and a survivors table; inspect a survivor
  locally with `uv run mutmut show <name>`. The raw results listing and
  `mutants/mutmut-stats.json` upload as the `mutation-report-mutmut` artefact.
- **Failed mutation runs:** the workflow wraps `uv` startup and the mutmut
  baseline in a bounded capture. On failure, it uploads the independent
  `mutation-failure-diagnostics-mutmut` artefact with `stdout.log`,
  `stderr.log` and `metadata.json`. This upload does not depend on the results
  file or the statistics file existing. The existing results/statistics upload
  still runs separately.
- **Diagnostic bound:** each stream retains its first 512 KiB, for at most
  1 MiB of output plus a small metadata file. Later bytes are drained from the
  process but discarded, and the metadata records observed, retained and
  truncated byte counts together with the command exit status. Retaining the
  prefix keeps the earliest startup or baseline diagnostic available when a
  process is noisy.
- **Pipe completion:** after the mutmut process exits, capture waits up to five
  seconds for both output pipes to reach EOF. If a descendant keeps a pipe
  open, the wrapper records incomplete evidence and fails the step after that
  grace period rather than waiting indefinitely.
- **Failure contract:** the capture wrapper returns the mutation command's
  non-zero status unchanged. A separate verification step fails with an
  actionable message if required logs or completed metadata are missing, and
  the diagnostic upload treats missing files as an error. A no-change run
  remains an intentional skip and does not require failure diagnostics.
- **Cancellation limit:** the runner uses a step timeout so later verification
  and upload steps have an opportunity to run. A hard job cancellation can stop
  those steps before they execute; the workflow attempts to retain partial
  diagnostics after a graceful cancellation, but does not guarantee upload
  after hard cancellation.

## Required permissions

The caller job must grant:

```yaml
permissions:
  contents: read
  id-token: write # resolves the pinned workflow source via OIDC
```

## Usage

```yaml
name: Mutation testing

on:
  schedule:
    - cron: "45 4 * * *" # daily; guard makes quiet days a no-op
  workflow_dispatch:

concurrency:
  group: mutation-testing-${{ github.ref }}
  cancel-in-progress: false

jobs:
  mutation:
    permissions:
      contents: read
      id-token: write
    uses: leynos/shared-actions/.github/workflows/mutation-mutmut.yml@<pinned-sha>
    with:
      paths: "src/"
```

## Inputs

| Input                 | Default       | Purpose                                                                                                                                                                                                        |
| --------------------- | ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `paths`               | `src/`        | Path prefixes containing mutable Python source.                                                                                                                                                                |
| `window-hours`        | `25`          | Detection window; keep one hour wider than the cadence.                                                                                                                                                        |
| `base-ref`            | `origin/main` | Reference scanned for changes.                                                                                                                                                                                 |
| `timeout-minutes`     | `90`          | Step timeout for the mutation run; the job ceiling is fixed at 360 minutes.                                                                                                                                    |
| `mutmut-version`      | pinned        | Tool version; the results parser is validated against it.                                                                                                                                                      |
| `module-prefix-strip` | `src/`        | Prefix removed before module-glob translation.                                                                                                                                                                 |
| `extra-args`          | (empty)       | Extra `mutmut run` arguments (shell-lexed).                                                                                                                                                                    |
| `python-version`      | `3.13`        | Python for uv; must be **3.13 or newer** (the workflow's helper scripts require it — the job fails fast otherwise) and must satisfy the project's `requires-python` (e.g. set `"3.14"` for `>=3.14` projects). |
| `install-makeutil`    | `false`       | Install the pinned Makefile parser on the mutants job's PATH before preflight, for a baseline suite that parses its Makefile.                                                                                  |
| `prepare-environment` | `false`       | Install the caller's locked dependencies and the pinned mutmut into a workflow-owned library directory on `PYTHONPATH`, so a nested `uv`/`python` the baseline spawns resolves the pinned mutmut.              |
| `preflight`           | `false`       | Validate the declared mutation environment before any mutant is enumerated; see [Mutation environment preflight](mutation-preflight.md).                                                                       |

## Validating the environment first

Set `preflight: true` once the repository declares what its mutation run needs
in `[tool.mutation-preflight]` (or `.github/mutation-preflight.toml`). The
preflight runs after change detection and before `mutmut run`, so a sandbox
path mutmut will not copy, an interpreter outside `requires-python`, a missing
command or a failing declared check stops the run before any mutant is
enumerated. It uploads `mutation-preflight-diagnostics-mutmut` under
`always()`, so a failed preflight still publishes its envelope and bounded
check logs. A repository that declares nothing is unaffected.

The full declaration schema and phase contract are in
[Mutation environment preflight](mutation-preflight.md). The preflight does not
replace the baseline: it establishes prerequisites, and the unmodified baseline
still comes from mutmut, run once from the sandbox the mutants use.

## Installing a caller prerequisite the job owns

The workflow owns the `mutants` job, so some preparation cannot be supplied
from a caller's own job: another job has no way to put a binary on this job's
`PATH`, and an environment exported in one job does not reach another. Two
default-off inputs let the caller ask the `mutants` job to prepare these
prerequisites itself, before preflight and before the mutation run.

Set `install-makeutil: true` when the baseline suite parses its Makefile. After
change detection, the mutants job runs the pinned `install-makeutil` composite
action before preflight, which installs the parser and appends its directory to
`GITHUB_PATH`. This ordering matters: the preflight checks the environment's
prerequisites and reports a missing one, while the conditional install is what
supplies this job's `PATH`.

Set `prepare-environment: true` when the baseline spawns its own `uv` or
`python`. Under the default contract, mutmut arrives through
`uv run --with mutmut==<pin>`, an overlay applied only to that command, which a
nested `uv` or `python` process the baseline starts does not see. Such a
process therefore resolves an environment without mutmut, and a mutated module's
`from mutmut... import` fails with
`ModuleNotFoundError: No module named 'mutmut'` before any mutant is enumerated.

With this input set, the job builds one library directory after change
detection and before preflight that holds the caller's locked dependencies and
the pinned mutmut together:

- It lives in `$RUNNER_TEMP/mutation-libraries`, outside the checkout, because
  mutmut copies the working tree into `mutants/` and a project-relative
  environment would be copied with it.
- It syncs the caller's dependencies with `uv sync --no-install-project`,
  passing `--locked` when the caller has committed a `uv.lock`, so that lock is
  authoritative when present. `--no-install-project` keeps the directory from
  carrying an unmutated copy of the package under test that could shadow the
  sandbox.
- It then installs `mutmut==<mutmut-version>` with `uv pip install --python`
  into the same directory.
- It appends the directory's `site-packages` to `PYTHONPATH` in `GITHUB_ENV`,
  so every later step, and every nested process the baseline spawns, resolves
  the pinned mutmut.

The delivery is a `PYTHONPATH` entry rather than an exported
`UV_PROJECT_ENVIRONMENT`. A caller's suite may run `uv venv --clear` or
`uv sync`, both of which honour `UV_PROJECT_ENVIRONMENT` and would prune the
pip-installed mutmut out of the shared environment; a `PYTHONPATH` entry is
untouched by either. A process started with `python -I` ignores `PYTHONPATH`,
so a caller whose baseline isolates its children that way still has to make
mutmut reachable by other means.

`prepare-environment` requires a uv-managed project. Both inputs default to
`false`, so existing callers are unaffected; with `prepare-environment` unset,
the run keeps its plain `uv run --with mutmut==<pin>` contract.

```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-mutmut.yml@<pinned-sha>
    with:
      install-makeutil: true
      prepare-environment: true
      preflight: true
```

## Notes

- The `mutmut-version` default is pinned because the results output and
  configuration surface change between releases (3.6 renamed `paths_to_mutate`
  to `source_paths` and dropped file-path run arguments). Override only
  alongside a parser check.
- mutmut runs the suite inside a `mutants/` working copy that contains
  only `tests/`, `test/`, `pyproject.toml`, `setup.cfg`, root `test*.py`, and
  whatever `[tool.mutmut] also_copy` lists. Tests that read other repo-root
  paths fail the baseline there — notably a workflow contract test reading
  `.github/workflows/`. Guard such tests with a module-level
  `pytest.mark.skipif(not <path>.exists(), ...)`, exclude them from mutmut's
  test selection, or add the paths to `also_copy`. With `preflight: true`, also
  declare each such path in `sandbox_paths`; the preflight then fails the job
  naming the path and the `also_copy` entry it needs, rather than leaving the
  baseline to discover it. (Observed live on the estate's first scheduled
  polythene run.)
- "No tests" survivors mean mutmut found no covering test for the
  function; they are coverage gaps rather than assertion gaps.
- Some survivors are equivalent mutants; triage before turning the
  table into test tasks, and use `# pragma: no mutate` (with a comment) for
  deliberate suppressions.
- GitHub disables cron triggers after 60 days of repository
  inactivity; an acceptable failure mode for an informational workflow.

## Local validation

Guard-path integration tests run under [`act`] via the shared harness:

```sh
ACT_WORKFLOW_TESTS=1 make test
```

See `tests/workflows/test_mutation_workflows.py` and
`docs/local-validation-of-github-actions-with-act-and-pytest.md`. The
mutation-run path itself is covered by the `workflow_scripts` unit tests, which
fake the `uv`/mutmut boundary.

[`act`]: https://github.com/nektos/act
