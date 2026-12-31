# Generate Coverage — Design Notes

This document captures the architectural choices for the `generate-coverage`
action and the evolution of its supporting scripts.

## Design Decisions

- *2025-11-06* — Coverage artefact names now include the runner operating
  system and architecture, with an optional caller-provided suffix. The
  metadata is computed by `set_outputs.py`, which detects the platform via a
  `plumbum`-driven Python subprocess and exposes the composed name to the
  workflow. The script migrated to `cyclopts` for CLI parsing so additional
  inputs can be mapped declaratively from the GitHub Actions environment.
- *2026-09-22* — `set_outputs.py` no longer binds Cyclopts' `Env("INPUT_")`
  globally. That binding was added so inputs could be mapped declaratively from
  the GitHub Actions environment, and it worked on GitHub-hosted runners
  because the step's `env:` block was the only source of `INPUT_*` variables.
  It does not survive nektos/act, which exports every declared composite input
  into the step environment under its dashed name: the `out` step then carried
  both `INPUT_ARTEFACT-NAME-SUFFIX` (act's copy) and
  `INPUT_ARTEFACT_NAME_SUFFIX` (the step's `env:` key), and because Cyclopts
  normalizes both spellings onto one parameter it aborted the step with
  "Parameter INPUT_ARTEFACT_NAME_SUFFIX specified multiple times". The two
  hyphenated inputs are now passed as explicit command-line arguments, which
  have no environment counterpart to collide with.

  The `detect`, `rust`, and `python` steps still set underscored `INPUT_*` keys
  in their `env:` blocks and their scripts still read them with a plain
  `os.environ` lookup, which stays correct because the two reads differ in
  kind. A plain lookup names one exact key, so it matches only the underscored
  variable and ignores act's dashed copy; nothing resolves the same input
  twice. The removed `Env("INPUT_")` binding was a *prefix* search, which
  Cyclopts resolves by normalizing each spelling onto the parameter, so it
  matched both copies and treated them as a duplicate. `set_outputs.py` reads
  `DETECTED_FMT`, `GITHUB_JOB`, `STRATEGY_JOB_INDEX`, `RUNNER_OS`, and
  `RUNNER_ARCH` for values the step computes or that the runner synthesizes,
  not for an input, so they have no dashed twin either way. See
  [`docs/local-validation-of-github-actions-with-act-and-pytest.md`](local-validation-of-github-actions-with-act-and-pytest.md)
  for the act-compatibility context.

  The guard is a *pair* of changes, and only the pair is checkable. An argument
  outranks the environment, so restoring the binding alone does not fail: the
  command line still satisfies the parameter and the duplicate never surfaces.
  The regression in
  `.github/actions/generate-coverage/tests/test_set_outputs.py` therefore
  carries a poisoned sentinel for both spellings and asserts the composed name
  contains no trace of it, which catches a reintroduced environment read *by
  value* rather than by watching for an error. Confirmed by mutation:
  reinstating the binding makes the `omitted_suffix` case — the one that leaves
  the flag off the command line — fail with the original "specified multiple
  times" message, while `empty_suffix` and `non_empty` still pass. That is the
  masking behaviour in miniature, and it holds for an explicit *empty* argument
  as much as a populated one: any argument satisfies the parameter, so the
  duplicate never surfaces. Removing the binding passes all three.

  Only `omitted_suffix` discriminates, and it is a synthetic case: the action
  always emits the flag, quoting an unset input's expansion rather than
  dropping the argument. So `empty_suffix` pins the production path's behaviour
  — an empty suffix composes the same name as an omitted one — but it cannot
  detect a reintroduced binding, because production invocation masks it too.
  The discriminating case earns its place by covering the invocation the action
  does not perform. The act fixture in
  `.github/workflows/test-generate-coverage.yml` holds the same property end to
  end.
- *2026-04-16* — Rust coverage runs now force LLVM via subprocess environment
  overrides instead of outer `cargo --config ...` flags when a repository
  configures the Cranelift backend. This keeps the action compatible with
  `cargo-llvm-cov`, which spawns nested Cargo commands that inherit environment
  variables but do not inherit the wrapper process's ad hoc `--config` flags.
- *2026-04-27* — Python coverage runs now execute inside an isolated,
  short-lived virtual environment (`.venv-coverage`) rather than relying on
  `uv run --with` or the system interpreter. `_ensure_coverage_venv()` creates
  or repairs the venv on first use, syncs the project dependencies into it via
  `uv sync --inexact --python`, installs tooling (`slipcover`, `pytest`,
  `coverage`) via `uv pip install --python`, and `_coverage_python_cmd()`
  caches the resulting interpreter command for the lifetime of the process.
- *2026-04-30* — Python coverage venv discovery now preserves the absolute
  venv interpreter path instead of resolving it through symlinks. On Linux,
  `.venv-coverage/bin/python` can point at `/usr/bin/python3.12`; passing the
  resolved target to `uv pip install --python` makes uv treat `/usr` as the
  install environment and trips externally-managed-interpreter protections. The
  action must pass the venv path itself to uv, and it logs the candidate paths,
  resolved targets, and selected uv command interpreter for diagnosis.
- *2026-06-16* — `install_cargo_nextest.py` now distinguishes GNU and musl
  Linux runtimes when selecting checksum keys. `_platform_key` delegates to
  `_is_musl`, which probes libc through `ctypes.CDLL` and logs the detected
  libc family so failures can be diagnosed from output logs.
- *2026-06-04* — Python coverage runs adopt `pytest-xdist` by default. A new
  `pytest-workers` input (default `auto`) is forwarded as `-n <workers>` to
  slipcover's pytest invocation, and `pytest-xdist` is installed alongside the
  existing coverage tooling. The slipcover tooling spec is pinned to
  `slipcover>=1.0.18` — the first release whose xdist plugin merges per-worker
  coverage transparently — so an older slipcover already present in the
  project's environment is upgraded by uv rather than left in place. The
  validator rejects `"0"` to keep `""` the single canonical way to disable
  parallelism: pytest-xdist treats `-n 0` as a no-op but the action's public
  contract documents only the empty value. Known caveat: slipcover 1.0.18's
  xdist plugin does not propagate `--omit` to worker processes, so projects
  whose tests live inside the source package see their reported line-rate drop
  until they relocate tests or set `pytest-workers: ""`. This is documented in
  the action's README.
- *2026-07-04* — `generate-coverage` now provisions its own pinned
  `cargo-binstall` before installing Rust coverage tooling, mirroring the
  `setup-rust` approach. The "Ensure cargo-binstall" step verifies any existing
  `cargo-binstall` against the pinned version (`v1.19.1`) and reuses it only on
  a match; on a mismatch, or when the binary is absent, it downloads the
  SHA-256-pinned installer script and verifies the freshly installed binary's
  version before continuing. This stops `cargo-llvm-cov` and `cargo-nextest`
  installation — both of which shell out to `cargo binstall` — from silently
  relying on an unpinned or stale binary already present on the runner. Both
  the fast (reuse) and install paths are covered by behavioural tests that
  execute the extracted step body against fake binaries and installers.
- *2026-08-05* — `generate-coverage` gained an optional `extra-cargo-args`
  input, declared in `action.yml` and forwarded to the Rust step as
  `INPUT_EXTRA_CARGO_ARGS`. The Rust step tokenizes the value once with
  `shlex.split` (`_parse_extra_cargo_args`), preserving shell quoting;
  malformed input is reported as "Invalid extra-cargo-args value" and exits
  with code 2 before Cargo starts (`_parse_extra_cargo_args_or_exit`). The
  command builder uses `--workspace` by default so `--exclude` has a package
  set to refine, but omits `--workspace` when parsed arguments select packages
  (`-p`, `-p<crate>`, `--package`, or `--package=<crate>`, detected by
  `_selects_packages`). Cargo treats `--workspace` as all workspace members, so
  leaving it alongside `--package` would over-report instead of narrowing
  coverage. The same parsed tokens reach the optional cucumber-rs coverage run,
  applying consistently to both invocations. Empty input preserves the previous
  command exactly.
- *2026-09-06* — `cargo-llvm-cov` is installed from the repository tool
  manifest (`.github/tool-manifest.toml`) at 0.9.0, and the "Ensure
  cargo-binstall" step is gone: nothing in the action shells out to
  `cargo binstall` any more, so the 2026-07-04 decision above is superseded.
  The trigger was cargo 1.100 nightlies enabling Cargo's new build-dir layout,
  which puts test executables under `debug/build/<package>/<hash>/out`;
  cargo-llvm-cov 0.6.24 searched `debug/deps` and failed with
  `failed to collect object files` after every test passed, and 0.9.0 reads the
  new layout. `install_cargo_llvm_cov.py` (shared byte for byte with
  `ratchet-coverage`) resolves the manifest entry through the `install-tool`
  resolver, refusing any other manifest schema, selects the archive for the
  runner's OS and architecture, downloads it with a 200 MB cap, verifies its
  SHA-256 against the manifest, extracts only the named member, probes the
  staged binary and publishes it with a rename beside the destination only when
  it reports exactly the pinned version. Resolution and the version probe are
  values (`ToolResolutionError`, `VersionProbe`) and the command boundary in
  `main` publishes every outcome as a bounded metric.
- *2026-09-23* — `python-source` entries are validated before the coverage
  environment exists. Slipcover splits the value on commas and strips nothing,
  so each entry is checked as Slipcover will read it; an empty or
  whitespace-only entry names no directory and fails with exit status 2 instead
  of reaching Slipcover. So does an entry with surrounding whitespace, which
  names a directory Slipcover would never find and would silently measure
  nothing; entries are not trimmed, because trimming only for validation would
  check one path and instrument another. So, too, does an entry that is
  absolute or resolves outside the repository through `..` or a symlink. The
  value itself is still forwarded verbatim. This folds the separate
  `python-coverage-source` input proposed alongside it into the one input, so
  callers have a single source scope.
- *2026-09-03* — The ratchet baseline cache moved from the full `actions/cache`
  action to the `actions/cache/restore` and `actions/cache/save` sub-actions at
  one pinned revision. The full action registers a post-job save of its own, so
  pairing it with an explicit save step gave the run-id-suffixed key two
  writers and every run lost the reservation. The lifecycle invariant is
  ordered rather than counted: the earlier step reads and does not write, the
  later writes and does not read. A dedicated always-run step reports bounded
  outcomes for both halves, with `skipped` distinguished from `disabled` so an
  earlier failure that skips the restore is not reported as a switched-off
  cache.
- *2026-09-03* — `all-features`, `all-targets`, and `doctests` inputs let one
  coverage job be a repository's whole test run instead of a second execution
  beside a separate test job. All three default to off. Feature selection is
  split along command/query lines: `feature_selection_args` is a pure builder,
  `feature_selection_diagnostics` a pure query returning the error and warning
  a selection deserves, and `check_feature_selection` the only place that
  writes output or exits, called once from `main`. That keeps the precedence
  rule in one place: `all_features` supersedes `with_default`, so
  `--all-features --no-default-features` can never be emitted, and it is
  rejected alongside a non-empty feature list rather than silently widening
  what the caller named. Doc tests are a separate Cargo target kind that
  `--all-targets` does not reach and `--doc` cannot be combined with, so they
  run afterwards as a plain uninstrumented `cargo test --doc --workspace`
  carrying the same feature selection. A caller's `RUSTFLAGS` reaches every
  Cargo invocation, because the spawned environment starts from a copy of
  `os.environ` and neither the coverage overrides nor the unset list names it.
- *2026-09-03* — The ratchet baseline cache became a shared contract across the
  two actions that persist one, `generate-coverage` and `ratchet-coverage`.
  Both restore through `actions/cache/restore` on a run-scoped key with a
  shared prefix as the restore-key, and save through `actions/cache/save` under
  that same key, at one pinned revision. The ordered invariant is that the
  earlier step reads and does not write and the later writes and does not read;
  any other pairing gives the key two writers, which loses the reservation, or
  restores again after the ratchet has advanced the file. A constant key would
  additionally freeze the baseline, because cache entries are immutable. The
  contract lives in `.github/actions/tests/test_ratchet_baseline_cache.py`,
  parametrized over both actions, so a third action adopting the pattern joins
  it by adding one entry. Each outcome is reported as a bounded log notice, a
  job-summary line, and a fixed `metric ratchet-cache.<half>=<state>` line.
- *2026-09-17* — Python coverage gained an optional `python-source` input and
  propagates the coverage environment to child processes. The input defaults to
  empty, so every existing caller keeps Slipcover's automatic source discovery;
  a non-empty value is forwarded verbatim as one `--source` argument placed
  before `--branch`, which keeps a comma-separated scope such as
  `episodic,alembic` a single Slipcover value rather than several paths. The
  action needs this because a repository adopting the main-owned coverage
  ratchet must not silently change which packages contribute to its metric.
  Separately, `_coverage_python_cmd()` now prepends the `.venv-coverage`
  scripts directory to `PATH` for the coverage process. Tests that create and
  then execute child executables previously ran them against whatever
  interpreter the runner's `PATH` found first, so they could not import the
  project development dependencies `uv sync` had installed into the isolated
  environment; prepending the directory makes the coverage environment the one
  those children inherit. The value has to travel as the run's explicit
  environment rather than on the command alone, because `run_cmd` re-applies
  the process environment to every command it runs and would otherwise
  overwrite it; `coverage_child_env()` is what the coverage runs pass, and an
  integration test proves the point by putting a sentinel executable only in
  the coverage environment's scripts directory and having the interpreter run
  it by bare name. Both decisions are reported in bounded form, one line each
  for the interpreter, the prepended directory and whether the scope is
  `default` or `configured`. The composed `PATH` is not reported, being
  unbounded, and the decision line carries the state rather than the scope
  itself, which the command logger already shows in the Slipcover command line.
- *2026-09-25* — Python coverage is measured on an explicitly resolved
  interpreter. A bare `uv venv` took whatever interpreter uv discovered first,
  and the action installed the newest uv on every run, so uv 0.12.19 moved pull
  requests to 3.14 while `main`'s baseline had been measured on 3.13 and every
  ratchet failed with no code change. `Setup uv` now installs an exact release.
  `scripts/resolve_python.py` chooses the interpreter (the `python-version`
  input, then `UV_PYTHON`, then `.python-version`, then the `python3` on
  `PATH`), installs it only when uv cannot find it, and fails rather than fall
  back on discovery. `run_python.py`'s `main` reads the result once and passes
  it down as `interpreter` to `uv venv --python`, rebuilding a leftover venv
  when one is given. The ratchet baseline key carries `py<major.minor>-`, so a
  change of interpreter restores nothing and starts a fresh baseline. Rust and
  Python baselines share one cache entry, so in a mixed repository the Rust
  baseline restarts with the Python one; that trade-off was accepted over
  splitting the entry.

## Rust Coverage Environment Overrides

### Problem Statement

Some Rust repositories set:

```toml
[profile.dev]
codegen-backend = "cranelift"
```

to speed up normal local builds. That is a valid repository-level choice, but
it breaks source-based coverage because `-Cinstrument-coverage` only works with
LLVM. Earlier versions of `run_rust.py` tried to work around this by launching
the outer coverage command with:

```text
cargo --config 'profile.dev.codegen-backend="llvm"' \
      --config 'profile.test.codegen-backend="llvm"' \
      llvm-cov ...
```

That looked correct at first glance, but it only affected the wrapper Cargo
process. `cargo-llvm-cov` then spawned nested `cargo test` or `cargo nextest`
processes, and those child processes still read the repository's
`.cargo/config.toml` with `codegen-backend = "cranelift"`. The result was the
same failure the action was supposed to prevent:

```text
error: `-Cinstrument-coverage` is LLVM specific and not supported by Cranelift
```

### Current Design

`run_rust.py` now splits the behaviour into two explicit pieces:

1. `get_cargo_coverage_env(manifest_path)` decides whether coverage-specific
   Cargo environment overrides are needed.
2. `_run_cargo(args, env_overrides=...)` merges those overrides into the
   subprocess environment before invoking Cargo.

When the target repository does not use Cranelift, `get_cargo_coverage_env()`
returns an empty mapping and the action behaves as before.

When Cranelift is detected, the helper returns:

```text
CARGO_PROFILE_DEV_CODEGEN_BACKEND=llvm
CARGO_PROFILE_TEST_CODEGEN_BACKEND=llvm
```

These variables are passed to the `cargo llvm-cov` subprocess and therefore
propagate into the nested Cargo commands that perform the actual compilation.

### Why Environment Variables Instead of `--config`

The environment-variable approach is intentional rather than incidental:

- Cargo child processes inherit environment variables by default.
- `cargo-llvm-cov` launches nested Cargo commands internally.
- Those nested commands do not inherit wrapper-only `--config` CLI arguments.
- Coverage therefore needs a transport mechanism that survives process
  boundaries.

Using `CARGO_PROFILE_DEV_CODEGEN_BACKEND` and
`CARGO_PROFILE_TEST_CODEGEN_BACKEND` keeps the override tightly scoped to the
coverage subprocess. The repository's checked-in configuration stays unchanged,
and non-coverage flows continue to use Cranelift if the repository asked for it.

### Where the Overrides Apply

The overrides are applied in both Rust coverage entry points:

- the main `cargo llvm-cov` run
- the optional cucumber.rs follow-up run when `with-cucumber-rs` is enabled

Both paths call the same `get_cargo_coverage_env()` helper so the logic does
not drift between the primary and follow-up coverage invocations.

### Behaviour of `env_overrides`

`_run_cargo(..., env_overrides=..., env_unsets=...)` accepts two optional
inputs:

- `env_overrides=None` means "do not add replacement values"
- `env_unsets=()` means "do not remove any inherited keys"
- when `env_overrides` is a mapping, apply these overrides
- when `env_unsets` is an iterable of key names, remove these inherited
  variables before applying overrides

The helper still starts from `os.environ` so it preserves PATH, toolchain
configuration, and the rest of the GitHub Actions runtime context, but it now
explicitly removes inherited `CARGO_PROFILE_DEV_CODEGEN_BACKEND` and
`CARGO_PROFILE_TEST_CODEGEN_BACKEND` before applying coverage overrides. That
prevents a caller or runner host from leaking an unrelated Cranelift preference
into coverage runs.

### Cranelift Detection Strategy

Cranelift detection is intentionally lightweight, but it checks two sources
before deciding coverage needs LLVM overrides:

- `_uses_cranelift_backend(manifest_path)` walks upward from the selected Cargo
  manifest directory and scans `.cargo/config.toml` plus `.cargo/config`.
- `_manifest_uses_cranelift_backend(manifest_path)` reads the selected
  `Cargo.toml`.
- The selected manifest is scanned for profile sections containing
  `codegen-backend = "cranelift"` or the single-quoted equivalent.

The action therefore catches repository-level Cargo config overrides and
per-manifest profile settings using two lightweight text scans:
`.cargo/config*` detection stays regex-based, while
`_manifest_uses_cranelift_backend()` walks the selected `Cargo.toml` line by
line and checks only `[profile]` sections.

### Known Limitations

The current detection path is intentionally simple and has limits developers
should understand:

- `.cargo/config*` detection is text/regex-based rather than
  TOML-structure-aware, so any matching `codegen-backend = "cranelift"`
  assignment in those files triggers the override. Manifest profile detection
  is likewise text-based: `_manifest_uses_cranelift_backend()` scans the
  selected `Cargo.toml` for `[profile]` and `[profile.*]` sections before
  matching `codegen-backend = "cranelift"` assignments inside them.
- It only inspects `.cargo/config.toml`, `.cargo/config`, and the selected
  `Cargo.toml`. It does not model configuration injected via CLI `--config`,
  environment-backed Cargo config beyond the explicit dev-profile unset, or
  other runtime indirection.
- It always applies the `dev` and `test` profile overrides once Cranelift is
  detected. The action currently does not try to mirror per-profile granularity
  from the repository config.
- Files that cannot be read as UTF-8 are ignored rather than failing the run,
  because the action prefers a conservative fallback over blocking coverage for
  an unrelated config parse issue.
- When `cargo-manifest` points to a workspace member,
  `_manifest_uses_cranelift_backend` only inspects that member's `Cargo.toml`.
  Profile overrides in the workspace root `Cargo.toml` are not scanned via this
  path. Use `.cargo/config.toml` at the workspace root to ensure detection
  works regardless of which member manifest is selected.

If the repository ever needs finer-grained handling, the next step would be a
real TOML parser plus table-aware resolution. The current design intentionally
stops short of that complexity.

## Shared Script Helpers (`common.py`)

### Purpose

`common.py` is a shared utility module imported by `run_rust.py`,
`run_python.py`, and `merge_cobertura.py`. It centralizes environment-variable
handling so error messages and exit codes are consistent across all scripts.

### Public API

<!-- markdownlint-disable MD013 -->
| Symbol          | Signature                               | Role                                                                              |
| --------------- | --------------------------------------- | --------------------------------------------------------------------------------- |
| `_required_env` | `(name: str) -> str`                    | Return the non-empty value of a required env var or exit with code 2.             |
| `_env_bool`     | `(name: str, *, default: bool) -> bool` | Parse a boolean env var; raise `typer.Exit(2)` for unrecognized non-empty values. |
<!-- markdownlint-enable MD013 -->

`_required_env` trims whitespace before testing emptiness so a variable set to
only spaces is treated as absent.

`_env_bool` accepts the following case-insensitive truthy values: `1`, `true`,
`yes`, `on`; and the following falsy values: `0`, `false`, `no`, `off`. Any
other non-empty value causes the script to print a diagnostic to stderr and
exit with code 2.

### Design Rationale

Prior to `common.py` each script declared its own inline `_required_env`
helper, leading to divergent exit codes and error messages. Centralizing the
helper ensures that a missing required variable always produces a message of
the form `Missing required environment variable: NAME` and exits with code 2,
regardless of which script is running.

Boolean environment variables similarly used Typer's built-in `envvar` binding,
which silently accepted any non-empty string as truthy. `_env_bool` replaces
that path to provide an explicit rejection of unrecognized values.

## Python Coverage Source Boundary

Slipcover instruments eligible Python files discovered during the test run. A
project can have more than one Python environment in play: uv may start the
coverage tool from the action's coverage environment while the repository's
`.venv` remains visible on the import path. Without an explicit boundary,
dependencies installed in that other environment's `site-packages` directory
can be selected for instrumentation. This can expose third-party source to
Slipcover's pre-instrumentation and make coverage collection fail before pytest
starts.

The optional `python-source` action input defines the inclusion boundary for
this case. `_resolve_python_source()` reads it and `_python_source_entries()`
splits it on commas exactly as Slipcover will, refusing an empty or
whitespace-only entry and an entry with surrounding whitespace.
`_sources_outside_repository()` then refuses any entry that is absolute, even
one inside the repository, or that resolves outside the repository root through
`..` or a symlink. It resolves each entry against the root it is given, so the
escape rule is testable without changing directory, and a resolution failure is
translated into the same validation error. The value is then passed unchanged to
`_coverage_args()`, which places one `--source` argument before `--branch`.
The paths are repository-relative and are interpreted by Slipcover from the
repository working directory.

An unset input, an empty string, or whitespace-only input produces no
`--source` option and keeps Slipcover's automatic source discovery. A non-empty
input containing an empty item, such as `femtologging,,generated`, is rejected
before coverage-venv setup or the Slipcover subprocess, as is an entry that
resolves outside the repository. Containing the boundary matters because
Slipcover resolves both the configured source and each candidate filename
before deciding whether a module is instrumentable, so a source that escaped
the repository would make a foreign environment's dependencies eligible for
instrumentation again. This distinction keeps the default backwards-compatible
while allowing callers to make the coverage scope explicit when their
environment contains foreign packages.

The boundary is intentionally an inclusion list rather than an `--omit` list.
It therefore remains effective for third-party dependencies selected from a
foreign virtual environment and defines what the coverage run is allowed to
instrument. For example, a project whose product package is `femtologging`
should pass `python-source: femtologging`; its test directory and dependency
`site-packages` are then outside the measured source boundary.

## Workspaces with no tests

### Decision

`generate-coverage` takes an `allow-no-tests` input, default `false`, that
passes `--no-tests=pass` to cargo-nextest. Since #231 the action runs nextest
by default, and nextest has exited 4 when it finds nothing to run since 0.9.85,
so a workspace whose crates have no tests failed with `error: no tests to run`.
The action version callers pinned before nextest was adopted ran plain
`cargo llvm-cov`, which tolerates an empty test set, so the repinned workflows
saw the failure as a regression.

### Why an input and not a new default

Tolerating an empty run by default would also pass a repository whose test
filter accidentally selects nothing, which is a failure worth seeing. The
tolerance is therefore opt-in and named in the caller's workflow. It is only
rendered with nextest, because `cargo test` already accepts an empty set, and
it reaches the cucumber.rs command because that command is built by the same
function. The flag is accepted among `cargo llvm-cov nextest`'s own options; a
real run on a crate with no tests (leynos/limela, run 36948744914) confirmed
that.

## Roadmap

- [x] Centralize environment-variable parsing helpers (`_required_env`,
  `_env_bool`) into `common.py` so error messages and exit codes are consistent
  across all generate-coverage scripts.
- [x] Extend artefact naming to include platform metadata and support custom
  suffixes.
- [x] Document the Rust coverage environment-override design for
  Cranelift-configured repositories.
- [x] Replace `uv run --with` ephemeral environments with a persistent,
  job-local `.venv-coverage` virtual environment to enable intra-process
  caching of the Python interpreter path via `functools.lru_cache` and to add
  broken-venv recovery.

## Python Coverage Venv Architecture

### Motivation

Running `uv run --with slipcover ...` on each invocation re-resolves
dependencies and creates a temporary environment on every call. A named venv
(`.venv-coverage`) is created once per job, reused on subsequent calls within
the same job, and discarded when the runner workspace is cleaned up.

### Lifecycle

1. `_ensure_coverage_venv()` checks whether `.venv-coverage` contains a Python
   executable.
   - If absent, it creates the venv via
     `uv venv --python <interpreter> .venv-coverage`, where `<interpreter>` is
     the path `scripts/resolve_python.py` resolved and `main` read from
     `GC_COVERAGE_PYTHON`. With no resolved interpreter it runs a bare
     `uv venv .venv-coverage`.
   - If present and an interpreter was resolved, it removes the existing venv
     and recreates it, because a leftover venv could sit on another Python than
     the one the baseline key names.
   - If present but broken (Python binary missing), it removes the existing
     path - unlinking files and symlinks and removing directories - and then
     recreates it.
2. `_ensure_coverage_venv()` syncs the current project into the venv with
   `uv sync --inexact --python <venv-python>` so tests can import project
   dependencies.
3. `_ensure_coverage_venv()` performs installation of `slipcover>=1.0.18`,
   `pytest`, `pytest-xdist`, and `coverage` into the venv using
   `uv pip install --python <venv-python>`. The `--system` flag is deliberately
   excluded to keep the installation isolated. The `slipcover>=1.0.18` floor
   forces uv to upgrade any older slipcover already installed by `uv sync`, so
   the xdist plugin needed for `pytest -n <workers>` coverage merging is
   guaranteed present.
4. `_coverage_python_cmd()` calls `_ensure_coverage_venv()` on first use, caches
   the resulting `plumbum` command via `functools.lru_cache`, and returns the
   cached value on all subsequent calls within the same process.

`<venv-python>` is the absolute path to the Python executable inside
`.venv-coverage`, not the result of resolving that executable through symlinks.
This distinction matters on Linux because venv Python executables commonly
symlink to the base interpreter. Resolving the symlink before invoking uv would
redirect installs back to the system Python and defeat the isolation provided by
`.venv-coverage`.

### Concurrency Model

GitHub Actions executes action steps sequentially in a single thread. The
`functools.lru_cache` memoized `_coverage_python_cmd()` accessor therefore
requires no explicit synchronization.

Inside the coverage command, pytest-xdist runs distinct worker processes.
Slipcover 1.0.18 creates a shared temporary directory in the controller.
Workers inherit the instrumentation settings, collect hits in memory and write
`coverage-gw*.json` on session finish. The controller merges available worker
reports into `merged.json` for the Slipcover command to combine with its own
counts. These files are internal to Slipcover and are separate from the
coverage.py data file.

A crashed worker can miss teardown. Surviving workers can therefore produce
partial results. The action propagates the unsuccessful command exit and
publishes no percentage. The integration test runs two workers with distinct
executed lines and disables worker restarts for the crash case. It uses the
same real Slipcover 1.1.0 fixture as the source boundary test.

In 1.0.18 the worker applies `--omit` to its import matcher but does not pass
it into the coverage collector. Use serial pytest when exclusions must apply
consistently on that release.

### Coverage Venv API

<!-- markdownlint-disable MD013 MD060 -->
| Symbol                                   | Role                                                                                   |
| ---------------------------------------- | -------------------------------------------------------------------------------------- |
| `_ensure_coverage_venv() -> str`         | Create or recover the venv, install project/tool dependencies, and return Python path. |
| `_coverage_python_cmd() -> BoundCommand` | Return the cached venv Python command.                                                 |
<!-- markdownlint-enable MD013 MD060 -->

## Addendum: prebuilt CI tool installation (2026-09-03)

`cargo-llvm-cov` and `cargo-nextest` follow separate installation strategies.
`cargo-llvm-cov` installed via a pinned `cargo-binstall` when this addendum was
written; since 2026-09-06 it installs from the tool manifest (see the design
decision of that date). `cargo-nextest` downloads its pinned official release
archive directly from `nextest-rs/nextest` and never invokes Cargo, so a
missing prebuilt binary is a hard error rather than a source build.

### Platform asset selection

`install_cargo_nextest.py` pins the target release with `CARGO_NEXTEST_VERSION`
and resolves a `ReleaseAsset` for the runner from
`CARGO_NEXTEST_RELEASE_ASSETS`, keyed by `_platform_key()`. That key covers
`linux-x86_64-gnu`, `linux-x86_64-musl`, `linux-aarch64-gnu`, `mac-universal`,
`windows-x86_64`, and `windows-aarch64`. `_platform_key()` distinguishes the
two Linux x86_64 and Linux aarch64 libc variants by delegating to `_is_musl()`,
which loads the runner's libc through `ctypes.CDLL` and treats the absence of
`gnu_get_libc_version` as musl. An unresolved key raises `typer.Exit(1)` from
`_release_for_platform()`, so an unsupported platform fails the installer
immediately.

### Two-stage digest verification

Each `ReleaseAsset` carries the expected archive SHA-256, and
`CARGO_NEXTEST_SHA256` separately pins the expected digest of the extracted
executable for each platform key. `install_cargo_nextest()` downloads the
archive, hashes it with `_sha256_path()`, and compares that hash against
`asset.sha256` before extraction proceeds. `_extract_binary()` then pulls only
the `cargo-nextest` (or `cargo-nextest.exe`) member out of the archive, and
`verify_nextest_binary()` hashes the extracted file and compares it against the
platform's pinned executable digest. Either mismatch raises `typer.Exit(1)` and
aborts installation.

### Atomic replacement

`install_cargo_nextest()` extracts the verified executable to a temporary path,
`destination.with_suffix(f"{destination.suffix}.tmp")`, inside the Cargo `bin`
directory rather than writing straight to `destination`. Only after both digest
checks succeed does it `chmod` the temporary file and call
`temporary_binary.replace(destination)`, which performs an atomic rename on the
same filesystem. A `finally` block removes any leftover temporary file.
Consequently, a failure at any earlier stage — download, archive digest,
extraction, or binary digest — leaves a previously installed `cargo-nextest`
binary at `destination` untouched.

### No source-fallback policy

The installer never calls `cargo install cargo-nextest` or any other
source-building command, on success or on failure. This mirrors the
`install-whitaker` action's approach and follows the Namespace runner adoption
recipe, which forbids a CI tool installer that can silently fall back to
compiling a tool from source: a source build on a Namespace runner would defeat
the point of using prebuilt, digest-verified binaries and could introduce a
much slower, non-reproducible installation path with a different provenance to
the pinned release.

## Addendum: pull-request baseline exclusion (2026-12-23)

`generate-coverage` and `ratchet-coverage` now exclude `pull_request` and
`pull_request_target` from their baseline cache save in every publication mode,
including `publish-baseline: always`. The condition is evaluated against the
run's event before the `always` or trunk-push alternative, so a pull request
can never replace the baseline it is being ratcheted against. The split
publisher's hand-over remains restricted to a successful `push` to
`refs/heads/main`, so neither path can hand a pull-request figure to another
runner.

The behaviour is contracted by
`.github/actions/tests/test_ratchet_baseline_publication.py`, which runs the
shipped save and hand-over conditions through `composite_fragments` with the
cache save step replaced by a local recording sink. It covers pull-request and
pull-request-target events in default and `always` modes, the eligible trunk
push and dispatch cases, and the failed, build-only, ratchet-disabled, `never`
and unnamed-artefact cases.
