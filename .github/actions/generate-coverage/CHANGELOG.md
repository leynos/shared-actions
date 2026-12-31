# Changelog

## Unreleased

- Offer opt-in instrumented build cleanup after generating the Rust report.

- `baseline-artefact-name` is now honoured with `publish-baseline: auto` and
  `always` as well as `never`, so one job can save the baseline to its own
  cache store and hand the figures to a publisher for another. Callers that do
  not set the input are unchanged.

- Never save the ratchet baseline on `pull_request` or `pull_request_target`,
  including when `publish-baseline: always` is set. The save condition now
  excludes those events, and the baseline hand-over remains restricted to a
  successful push to `refs/heads/main`. Regression tests evaluate the shipped
  conditions through the composite fragment harness against a recording sink.

- Fix the `coverage-command` shutdown (issue 738). The wrapper now adopts
  orphaned descendants as a child subreaper on Linux, so a worker that starts
  its own session cannot escape. After SIGTERM every process gets the grace
  period, not only the group leader, and only then are the group and remaining
  children killed and reaped. No saved PID is ever signalled, so a recycled PID
  cannot be hit. A command killed by a signal now reports 128 plus the signal,
  as a shell does, not a wrapped negative status. Only Linux can adopt a worker
  that left the group; elsewhere the group signal is the only cover.

- Add a `prepare-command` input: a shell command that runs once before the
  timed coverage step, for a repository whose tests start nested builds that
  can wait a long time for a shared compile slot. The step has no wall-clock
  cap of its own, so that wait is no longer charged to `cargo-wait-timeout`,
  which exists to catch a hang; the job's `timeout-minutes` still bounds it. It
  runs under `bash -euo pipefail` in the job's environment, and a non-zero exit
  fails the step before any coverage run starts. Empty (the default) changes
  nothing. Callers that delegate a nextest setup-script warm-up to a Make
  target pass `prepare-command: make prepare-nested-builds`, so the delegated
  warm-up finds the work done. See issue 736.

- Add a `coverage-command` input: a shell command that produces the Rust
  coverage report in place of the action's own `cargo llvm-cov` run, for a
  repository whose suite a bare `cargo llvm-cov --workspace` cannot measure
  (excluded crates, composed passes, a test driver, per-target compiler flags).
  The command receives the report path in `GC_COVERAGE_OUTPUT` and the format in
  `GC_COVERAGE_FORMAT` and must leave a non-empty `lcov` or `cobertura` report
  there. The action keeps the percentage, ratchet, baseline, artefact and
  hand-over logic. The cargo-driven inputs that the command would ignore are
  refused alongside it. A command past `cargo-wait-timeout` gets SIGTERM, then
  SIGKILL after ten seconds, in its process group and in every descendant, even
  one in a group of its own. The default (empty) changes nothing.

- Add a `ratchet-floor` input (default 85, a number from 0 to 100 with at most
  two decimals). A baseline above the floor no longer ratchets: a run passes
  while coverage is at or above the floor, the baseline tracks the current
  figure up or down, and a drop of more than one point warns. A baseline at or
  below the floor ratchets as before. This stops a repository that first
  measures a trivially high figure from being held to it. `ratchet-floor: 0`
  restores the previous behaviour, except for the exact-decimal correction
  below. `ratchet_coverage.py` gains `--floor` and `--language`. Figures and
  the floor are now compared as exact decimals, so a drop of exactly one point
  is never mistaken for a larger one by binary floating-point error. A
  non-finite current figure is refused, and a non-finite stored baseline reads
  as 0.

- Fix the interpreter step failing on Windows with "No interpreter found at
  path". Git Bash's `command -v python3` prints the interpreter without its
  `.exe`, and uv refuses a path to a file that does not exist. The step now
  adds the `.exe` when only that file exists.

- Add the pieces for splitting main coverage across runner providers: a
  `publish-baseline: never` value (no restore, ratchet or save), a
  `baseline-artefact-name` input that hands the measured figures on from a
  successful trunk push, a `build-only` input that compiles the instrumented
  test binaries without running them, and the companion
  `publish-coverage-baseline` action that ratchets and saves the handed-over
  figures. Defaults leave every existing caller unchanged.

- Add an optional `extra-cargo-args` input whose shell-parsed tokens are
  appended to every `cargo llvm-cov` invocation, including the optional
  cucumber-rs run. `--workspace` remains the default; package selectors (`-p`,
  `--package`, or `--package=<crate>`) suppress it to narrow coverage, while
  `--exclude <crate>` retains it to refine the workspace selection. The same
  package selection and feature flags are forwarded to the `build-only` warm-up
  and to the separate `cargo test --doc` run, with `--exclude-from-test` mapped
  to `--exclude`, so both compile the scoped set. Leaving the input empty
  preserves the existing command.

- Never archive or reuse an interpreter-bound uv script environment. `uv run`
  builds each PEP 723 script environment under `environments-v2`, bound to the
  interpreter that built it. A cache restored on a runner whose Python patch
  version differs then fails before the first script runs: the Windows venv
  launcher exits 103 with "did not find executable", which stopped every Windows
  `build-release` lane on PR #412. `Setup uv` now sets `prune-cache: true`, so
  no environment is saved and the cache key moves off archives that already
  contain one, and a `Prune restored uv cache` step removes anything a calling
  workflow's own `Setup uv` restored into the shared cache directory before
  this action invokes `uv`.
- Add an `allow-no-tests` input (default `false`). `use-cargo-nextest` has
  defaulted to true since nextest was adopted (#231), and nextest has exited 4
  when it finds nothing to run since 0.9.85, so a workspace with no tests
  failed with `error: no tests to run`. A caller whose crates have no tests sets
  `allow-no-tests: true`, which passes `--no-tests=pass`. The default stays
  off so that a test filter that accidentally selects nothing still fails
  rather than passing silently. The input has no effect when
  `use-cargo-nextest` is `false`.
- Fix the `out` step aborting under nektos/act with "Parameter
  INPUT_ARTEFACT_NAME_SUFFIX specified multiple times". act exports every
  composite input into the step environment under its dashed name, so
  `INPUT_ARTEFACT-NAME-SUFFIX` arrived alongside the underscored
  `INPUT_ARTEFACT_NAME_SUFFIX` the step's own `env:` block set. Cyclopts
  normalizes both spellings onto one parameter, so the blanket `Env("INPUT_")`
  binding resolved that parameter twice and aborted before the outputs were
  written. The step now passes `output-path` and `artefact-name-suffix` as
  explicit command-line arguments, and `set_outputs.py` no longer binds
  `Env("INPUT_")`. An argument cannot collide with an environment variable, so
  the step behaves identically under act and on GitHub-hosted runners; no
  exception is caught or suppressed. The step carries those values in
  `GC_`-prefixed variables, not `INPUT_`-prefixed ones, so that act's dashed
  copy of an input never sits beside a variable this action sets. The `file`,
  `format`, and `artefact-name` outputs are unchanged, as is the
  `publish-artefact` default of `"true"`.
- Guard that fix with an act fixture of its own,
  `.github/workflows/test-generate-coverage.yml`, driven by the pytest harness
  under `ACT_WORKFLOW_TESTS=1`. The lane is `workflow_dispatch`-only and stays
  GitHub-hosted: act ignores a workflow's `on:` clause, so the trigger claims
  nothing about where the job runs, and the harness maps only the
  `ubuntu-latest` image, so the Ubicloud label the repository's other
  self-tests take would make act print "Skipping unsupported platform" and run
  no step. It reaches cargo through `cargo-manifest`, so it states both a
  `cargo-wait-timeout` and a `timeout-minutes` the watchdog cannot pre-empt:
  240 s against the `coverage` tier's 30 minutes, which is the smallest tier
  the 600 s outside-window allowance and 900 s margin leave available.
- Stop a warm Python dependency cache from breaking `uv venv`, on the suspected
  cause that restored `~/.cache/uv/environments-v2` script environments, bound
  to the interpreter and runner that built them, were unusable elsewhere. The
  cache no longer stores that directory, and its key and restore key now name
  the architecture, the runner environment and the resolved `major.minor`
  (`<os>-<arch>-<environment>-py3.13-py-deps-<hash>`). Existing callers restore
  no Python dependency cache on their first run after upgrading, and the next
  run saves one under the new key. A failing `uv venv` now prints uv's stderr
  (#547).
- Measure Python coverage on an explicitly resolved interpreter. `Setup uv`
  installs an exact uv release (0.12.19). A new `Resolve coverage interpreter`
  step chooses the `python-version` input, then `UV_PYTHON`, then
  `.python-version`, then the `python3` on `PATH`, and `.venv-coverage` is
  built with `uv venv --python`. The ratchet baseline key gains the
  interpreter's `major.minor` (`ratchet-baseline-<os>-py3.13-<run_id>`), so a
  change of interpreter starts a fresh baseline. Existing Python callers
  restore no baseline on their first run after upgrading, which passes, and
  their next push to `main` saves one under the new key.
- Add the optional `python-source` input for preserving a deliberate Slipcover
  source scope. Its comma-separated value is passed unchanged as one `--source`
  argument before `--branch`; empty values preserve default source discovery.
- Validate a non-empty `python-source` before the coverage environment is
  created. The scope is an inclusion boundary: it keeps dependencies installed
  in a foreign virtual environment's `site-packages` directory out of
  Slipcover's instrumentation. An empty entry is refused, as is an entry with
  surrounding whitespace, which names a directory Slipcover would never find,
  and an entry that is absolute or resolves outside the repository through `..`
  or a symlink, since Slipcover resolves the source and would otherwise admit
  those dependencies again.
- Prepend the coverage environment's scripts directory to `PATH` while running
  Python coverage, passing it as the run's explicit environment because
  `run_cmd` re-applies the process environment and would otherwise overwrite a
  `PATH` bound to the command alone. Test-created child executables now use the
  same environment and can import project development dependencies installed by
  `uv sync`. The run reports the coverage interpreter, the prepended scripts
  directory, and whether the source scope is `default` or `configured`. The
  composed `PATH` is not reported, being unbounded, and the decision line
  carries the state rather than the scope, which the command logger already
  shows in the Slipcover command line.

- Correct the canonical timeout arithmetic for this action's own watchdog.
  The requirement was stated as three terms and one window per coverage step;
  both were wrong. The watchdog now carries a report-phase allowance, covering
  what `cargo llvm-cov` spends after nextest's clock stops merging profile data
  and writing the report out, which is distinct from the termination safety
  margin that applies after a timeout cancellation. The job ceiling is now a
  sum of watchdog *windows* rather than of coverage steps, because a step
  passing `doctests: 'true'` runs `cargo llvm-cov nextest` and then an
  uninstrumented `cargo test --doc --workspace`, arming the watchdog for each.
  Netsuke measured both faults on its own lanes: run 34914144521's log prints
  the budget twice, and its report phase was 274 s against 91 s and 86 s on
  runs 34897199699 and 34920593593. Sizing a doctest-enabled step for one
  window understates its job's ceiling by a whole watchdog budget, which is the
  inversion that cancels a job before the watchdog can report the overrun. The
  `cucumber-rs` pass is a third such invocation, so a step asking for it as
  well arms three windows. The arithmetic is stated once, in
  `docs/users-guide.md` under "Test timeouts: four tiers, outermost last"; this
  action's README records the `cargo` invocations a step can make, and which
  inputs add them, and links there rather than restating it.

- Bump the pinned `cargo-nextest` release from 0.9.120 to 0.9.145, which fixes
  the spurious
  `warning: could not find build script output file at …/build/<hash>/output`
  flood that a workspace package with a build script produced under Cargo's new
  build-directory layout. Before 0.9.131, nextest replayed a build script's
  `cargo::rustc-env` directives by opening `<out_dir>/../output` by hand, which
  depends on Cargo's internal build-directory layout; nextest-rs/nextest
  `#3168` reads those directives from the structured `build_script_info` in
  Cargo's own JSON build messages instead, and only falls back to the raw-file
  parse for a nextest archive written by an older release. The fallback does
  not apply to this action, which always runs a live `cargo llvm-cov nextest`
  build, so the warnings stop. Both checksum tables are refreshed: each
  archive's SHA-256 is taken from the checksum file the release itself
  publishes, and each extracted `cargo-nextest` binary's SHA-256 was computed
  from the verified archive.

- Add a `publish-artefact` input, defaulting to `true`, which suppresses the
  `Archive coverage` upload when set to `false`. The step kept its `always()`
  condition, since a caller that opts out still needs the rest of the action to
  run and the always-run condition is what keeps a tripped ratchet diagnosable;
  the opt-out is an added conjunct. A repository that forbids coverage
  artefacts on pull-request-reachable workflows can now call the action without
  publishing one, while every existing caller keeps uploading because the
  default is unchanged.

- Install `cargo-llvm-cov` from the tool manifest at 0.9.0, replacing the
  `cargo-binstall` of 0.6.24. cargo 1.100 nightlies (from 2026-08-22) use
  Cargo's new build-dir layout, which places test executables under
  `debug/build/<package>/<hash>/out`; 0.6.24 searched `debug/deps` and failed
  with `failed to collect object files` after every test had passed, which is
  what statelet's coverage lane has reported since its toolchain moved to
  nightly-2026-08-23. 0.9.0 reads the new layout. The installer resolves the
  manifest entry with the `install-tool` resolver, downloads the release
  archive, verifies its SHA-256 against the manifest, extracts only the named
  member, stages it beside the destination and publishes it with a rename so no
  reader sees a partial executable, and reuses an installed binary that already
  reports exactly the pinned version. The `Ensure cargo-binstall` step is
  removed, as nothing in this action invokes `cargo binstall` any more, and
  `~/.cargo/bin/cargo-binstall` leaves the Cargo cache paths.
- Refuse a `publish-baseline` that is neither `auto` nor `always`, before the
  action restores anything, rather than treating an unrecognized value as
  `auto`.

- By default, publish the ratchet baseline only on a push to
  `refs/heads/main`. The save step had no event guard, so a `workflow_dispatch`
  gathering warm-cache evidence published a new baseline instead of reading the
  generation it was measuring, and a push to any branch could advance the
  baseline that later pull requests are measured against. The new
  `publish-baseline` input takes `auto`, the guarded default, or `always` for a
  repository whose merges fire no push event or whose trunk is not called
  `main`.

- Keep `RUN_RUST_CARGO_WAIT_TIMEOUT` ahead of the new input. The input reaches
  the script under its own name, so a step no longer replaces a caller's
  job-level budget with this input's default.
- Refuse a watchdog budget that is not finite and greater than zero. Now
  that it is a public input, anything `float()` accepts could reach it: a `nan`
  budget never expires, an infinite one defers to the platform, and a
  non-positive one kills a healthy build immediately.

- Raise the cargo watchdog default from 600 to 1800 seconds and expose it as
  the `cargo-wait-timeout` input. The old figure suited a lane that restored a
  `target` archive; a lane that lets sccache own compiler output has the whole
  instrumented compile to do inside the budget on a cold store, and netsuke's
  first trunk run after that change was killed at 600 s having finished all
  2,790 tests at about 512 s.
- Report the budget as `cargo watchdog budget: <seconds>s` before cargo
  starts, and name both the budget and how to raise it when it expires. A cold
  build and a hang look identical from outside, and the message used to send
  the reader looking for a deadlock.

- Emit one stable metric line per ratchet cache outcome,
  `metric ratchet-cache.restore=<state>` and
  `metric ratchet-cache.save=<state>`, alongside the existing notice and job
  summary. The names are fixed and the values come from the closed outcome
  vocabularies, so a log scraper sees bounded cardinality and no cache key,
  path, or run identifier.
- Move the unpinned-cache-reference contract to a repository-wide test covering
  every action under `.github/actions`, which also requires all of them to
  share one pinned revision. The baseline cache lifecycle contract moves
  alongside it, parametrized over both actions that persist a ratchet baseline.

- Add `all-features`, `all-targets`, and `doctests` inputs so one coverage job
  can be a repository's only test execution. All three default to off.
  `all-features` supersedes `with-default-features` and is rejected alongside a
  non-empty `features` list. `all-targets` covers benches, examples, and every
  test target; doc tests are a separate target kind, so `doctests` runs
  `cargo test --doc --workspace` afterwards, uninstrumented, with the same
  feature selection.
- Stop every ratchet run failing its cache reservation. "Restore baselines"
  used the full `actions/cache` action, which registers a post-job save of its
  own, so it and the explicit "Save baselines" step both wrote the same
  run-id-suffixed key and each run logged
  `Failed to save: Unable to reserve cache ... already exists`. The two steps
  now use the `actions/cache/restore` and `actions/cache/save` sub-actions at
  one pinned revision, so exactly one step writes the key. The pair now reports
  bounded restore and save outcomes in the log and job summary, naming neither
  the key nor the baseline paths, and distinguishing a step skipped by an
  earlier failure from a ratchet that is switched off.
- Pin every `actions/cache` reference to the v6.1.0 commit
  `55cc8345863c7cc4c66a329aec7e433d2d1c52a9` in place of the moving `v4` tag.
  The Cargo artefact and Python dependency caches used the tag, which breaks
  the repository's pinning policy and can resolve to releases a transparent
  runner cache does not intercept.
- Stop archiving the `target` tree. The Cargo cache now covers the Cargo
  binaries, registry, and Git index only; sccache carries compiler output.
- Add a `cache-provider` input. The default preserves the existing GitHub
  caches for uv, Cargo artefacts, and Python dependencies. Set it to `external`
  when the caller mounts those paths through one external cache owner, such as
  a Namespace cache volume; the action then disables its overlapping caches.
  Ratchet baseline caching remains unchanged.
- Preserve setup-uv's automatic GitHub-hosted versus self-hosted default and
  report bounded Cargo, Python, and uv cache outcomes in the log and job
  summary.
- Download `cargo-nextest` directly from its pinned official release and verify
  both the archive and executable SHA-256 digests. This removes
  cargo-binstall's QuickInstall substitution and any source-build fallback.
- Log bounded, structured events for the `cargo-nextest` download attempt and
  duration, the archive digest outcome, the executable digest outcome, and the
  install outcome.
- Separate the executable digest comparison, which is now pure and returns a
  `BinaryDigest`, from the reporting the orchestration performs
- Prepend the Cargo bin directory to `PATH` and `GITHUB_PATH` after installing
  a verified `cargo-nextest`, and fail when an unverified binary still shadows
  it, so later steps cannot run the binary that failed verification. Do the
  same when an already-installed binary is reused, so a custom `CARGO_HOME`
  whose `bin` directory is absent from `PATH` still resolves afterwards.
- Cap the `cargo-nextest` archive download at 200 MB and fail closed,
  deleting the partial file, once a response exceeds it. The digest check
  protects integrity, not disk space, and only runs after the whole response
  has landed, so an unbounded or redirected response could otherwise fill the
  runner's disk first.
- Report the `cargo-nextest` installation in the job summary, mirroring the
  Whitaker action, with a bounded set of `cargo-nextest.` metrics for the
  download outcome (duration and byte count), the archive digest outcome, the
  executable digest outcome, and the install outcome, including the reuse path.

- Stop masking coverage failures with an empty-artefact-name error. The
  "Archive coverage" step runs with `if: always()`, but the step that computes
  its artefact name previously did not, so any earlier failure (for example a
  tripped ratchet gate) skipped the name computation and the upload failed with
  a confusing empty-artefact-name error that hid the real cause. The
  name-computing step now also runs with `if: always()`, and the upload falls
  back to a run-scoped name if it still cannot be computed, so a failing run
  surfaces its real error and still archives its coverage report.

- Add a `language` input (`auto`, `rust`, `python`, `mixed`; default `auto`) to
  force the coverage scope. `auto` preserves the existing manifest-based
  detection. Explicit values fail fast when their prerequisites are absent:
  `rust` requires a resolved Cargo manifest and ignores a configuration-only
  `pyproject.toml` (no `[project]` table); `python` requires a syncable
  `pyproject.toml` with a `[project]` table, matching the action's `uv sync`
  contract; `mixed` requires both. This lets a Rust-only repository that keeps
  a tooling-only `pyproject.toml` (for Ruff, Pylint, ty, etc.) set
  `language: rust` and keep generating `lcov`, which `auto` would otherwise
  reject by classifying the repository as mixed. Callers that omit `language`
  are unaffected.

- Fix the coverage ratchet baseline freeze. The "Save baselines" step wrote a
  constant, run-id-less cache key (`ratchet-baseline-<os>`) guarded by
  `cache-hit != 'true'`, while "Restore baselines" recovered a run-id-suffixed
  key (`ratchet-baseline-<os>-<run_id>`) via a prefix restore-key. Because
  GitHub Actions cache entries are immutable, the constant key could only be
  written once and then froze the baseline until the 7-day eviction, so the
  ratchet never advanced when coverage improved and false-tripped "Coverage
  decreased" on pull requests for repositories with any coverage
  nondeterminism. The save step now uses the same run-id-suffixed key as the
  restore step's primary key and drops the `cache-hit` guard, so every main run
  persists a fresh baseline that later runs recover via the restore-key prefix
  (newest matching entry wins). No inputs change.
- Add a provisional symmetric +/-1 percentage-point dead-band to the coverage
  ratchet comparison (`ratchet_coverage.py`). Coverage within one absolute
  percentage point of the stored baseline is treated as noise: the run passes
  and the baseline is held. A drop of more than one point below the baseline
  still fails ("Coverage decreased"); a rise of more than one point above the
  baseline advances it. Holding the baseline within the band prevents a
  nondeterministic low run from false-tripping the gate and a lucky-high run
  from inflating the baseline so the next normal run fails. The tolerance is a
  single named constant (`RATCHET_TOLERANCE_PP = 1.0`).
- Omit `--summary-only` from `cargo llvm-cov` for the file formats
  (`lcov`, `cobertura`). With the flag, cargo-llvm-cov exports only summary
  information, so reports lacked per-line execution records (LCOV `DA` lines,
  Cobertura `<line>` elements) and changed-line coverage gates (e.g. CodeScene)
  had nothing to evaluate. Streamed formats keep the flag so stdout remains
  parseable.
- Ensure a pinned `cargo-binstall` (`v1.19.1`) is present before installing
  Rust coverage tooling. The new "Ensure cargo-binstall" step verifies any
  existing binary against the pinned version and reuses it only on a match;
  otherwise it downloads the checksum-pinned installer script and verifies the
  freshly installed version. This keeps the `cargo-llvm-cov` install from
  relying on an unpinned or stale binary already on the runner.
- Run the Python coverage suite under `pytest-xdist` by default. The new
  `pytest-workers` input (default `auto`) is forwarded to slipcover's
  `pytest -n` flag; set it to `""` to restore serial execution. `pytest-xdist`
  is installed alongside `slipcover`, `pytest`, and `coverage`. Note that
  slipcover 1.0.18's xdist plugin drops `--omit` on worker processes — see
  README for the implication for projects with co-located in-package tests.

## v1.3.15 (2026-04-30)

- Preserve the `.venv-coverage/bin/python` path when installing coverage
  tooling. Linux venv Python executables are often symlinks to the base
  interpreter, and resolving the symlink made `uv pip install --python` target
  the externally managed system Python instead of the coverage venv.

## v1.3.14 (2026-04-28)

- Run Python coverage tooling in an isolated, job-local virtual environment
  (`.venv-coverage`) instead of using `uv run --with`. The venv is created once
  per process, reused across calls within the same job, and repaired
  automatically when the Python executable is missing.
- Project dependencies are synced into the venv via
  `uv sync --inexact --python`; `slipcover`, `pytest`, and `coverage` are
  installed via `uv pip install --python` without `--system`.
- Broken-venv recovery: if `.venv-coverage` exists but its Python executable
  is absent or a non-directory placeholder occupies its path, the directory is
  removed and recreated before proceeding.

## v1.3.13 (2026-04-16)

- Override Cranelift coverage builds via
  `CARGO_PROFILE_DEV_CODEGEN_BACKEND=llvm` and
  `CARGO_PROFILE_TEST_CODEGEN_BACKEND=llvm` so `cargo llvm-cov` child cargo
  processes inherit the LLVM backend.
- Remove the outer `cargo --config profile.*.codegen-backend="llvm"` prefix
  workaround from Rust coverage command construction.

## v1.3.12 (2026-02-18)

- Add optional `cargo-manifest` input for repositories where `Cargo.toml`
  lives outside the repository root.
- Detect Rust projects using root `Cargo.toml` first, then fall back to
  `cargo-manifest` when provided and present.
- Pass `--manifest-path <selected-manifest>` to `cargo llvm-cov` runs.

## v1.3.11 (2026-01-12)

- Add `use-cargo-nextest` input (default true) and run Rust coverage via
  `cargo llvm-cov nextest` when enabled.
- Install `cargo-nextest` via cargo-binstall with pinned version and checksum
  verification; create a temporary nextest config when none is present.

## v1.3.10 (2025-11-11)

- Remove the step that attempted to ``uv pip install --system`` Python
  dependencies and instead run slipcover/pytest via ``uv run`` so the action
  works on environments where the system interpreter is marked as
  externally-managed (e.g. Ubuntu 24.04).

## v1.3.9 (2025-11-06)

- Include runner OS and architecture in uploaded coverage artefact names.
- Add optional `artefact-name-suffix` input, so callers can customize naming.
- Expose new `artefact-name` output for referencing archived coverage artefacts.

## v1.3.8 (2025-09-06)

- Invalidate dependency cache when the action version changes by using
  a `cache-suffix` in the `setup-uv` step. Applies even when
  `github.action_ref` is empty (local path usage) thanks to the `github.sha`
  fallback.

## v1.3.7

- Include job identifier and matrix index in the coverage artefact name to
  avoid collisions in matrix workflows.

## v1.3.6 (2025-07-28)

- Log the current coverage percentage after each run. When ratcheting is enabled
  and a baseline exists, the previous percentage is printed as well.
- Extracted baseline reading into a shared helper and improved error handling.

## v1.3.5

- Fix ratchet step ordering so coverage is checked after Python results are
  available.

## v1.3.4

- Force reinstall of `cargo-llvm-cov` so cached binaries don't cause the
  installation step to fail.

## v1.3.3 (2025-07-27)

- Install `cargo-llvm-cov` automatically when running Rust coverage and cache
  the binary along with Cargo artefacts.

## v1.3.2 (2025-07-26)

- Pin `setup-uv` step to v6.4.3.

## v1.3.1 (2025-07-06)

- Parse coverage XML using `defusedxml` for better security.
- Fix formatting in the Python runner and improve Rust coverage parsing.

## v1.3.0 (2025-07-06)

- Add optional ratcheting support via `with-ratchet`. Coverage percentages for
  Rust and Python are tracked separately and compared against their respective
  baselines.
- Improve baseline caching to allow updates and consolidate ratcheting steps.

## v1.2.0 (2025-06-26)

- Support projects containing both Python and Rust. Cobertura reports from
  each language are merged using `uvx merge-cobertura`.

## v1.1.2 (2025-06-25)

- Merge detection and validation into a single step to simplify the workflow,
  routing the `lang` output directly from the `detect` step.
- Enable strict mode in the detection step and explicitly use Bash.

## v1.1.1 (2025-06-24)

- Automatically install `slipcover` and `pytest` using `setup-uv` when running
  Python coverage.

## v1.1.0 (2025-06-23)

- Support Python projects by running `slipcover` when `pyproject.toml` is
  present.
- Expose `file` and `format` outputs.
- Default coverage format changed to `cobertura`.
- Fail fast if both `Cargo.toml` and `pyproject.toml` exist.

## v1.0.0 (2025-06-20)

- Initial version using `cargo llvm-cov` for Rust projects.
