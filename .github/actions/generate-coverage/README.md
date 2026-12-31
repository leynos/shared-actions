# Generate coverage

Run coverage for Rust, Python, or mixed Rust+Python projects.

Run code coverage for Rust projects, Python projects, and mixed Rust + Python
projects. The action uses `cargo llvm-cov` (with `cargo nextest` by default)
when a `Cargo.toml` is present and `slipcover` with `pytest` when a
`pyproject.toml` is present. If the repository root does not contain a Cargo
manifest, set `cargo-manifest` to point to a nested `Cargo.toml`. It installs
the project dependencies plus `slipcover`, `pytest`, and `coverage`
automatically via `uv` into an isolated throwaway virtual environment
(`.venv-coverage`) before running the tests, so no system-level Python installs
are required. Its scripts directory is prepended to `PATH` for the coverage
process, so child executables created by tests use the same project
environment. When Rust coverage is required, `cargo-llvm-cov` is installed from
the repository's tool manifest (`.github/tool-manifest.toml`): the entry names
the release archive and its SHA-256 digest per target, and the installer
extracts only the named member. `cargo-nextest` is downloaded directly from its
pinned official release; both the archive and extracted binary have fixed
SHA-256 digests. Neither has a Cargo source-build fallback. If both
configuration files are present, coverage is run for each language and the
Cobertura reports are merged using `uvx merge-cobertura`.

## Flow

```mermaid
flowchart TD
    A[Start] --> B{Project type?}
    B -- Both present --> C[Set lang=mixed]
    B -- Cargo.toml only --> D[Set lang=rust]
    B -- pyproject.toml only --> E[Set lang=python]
    B -- Neither --> F[Exit with error]
    C --> G{lang}
    D --> G
    E --> G
    G -- rust --> H[Run cargo llvm-cov nextest]
    G -- python --> I[Run slipcover with pytest]
    G -- mixed --> J[Run both & merge]
    H --> K[Set outputs]
    I --> K
    J --> K
    K --> L[End]
```

## Rust coverage environment propagation

Figure: sequence diagram showing how `run_rust.py` derives coverage-specific
Cargo environment overrides for Cranelift-configured projects and passes them
into `_run_cargo`, including the optional cucumber.rs follow-up run. Internally
`_run_cargo` starts from the current process environment, removes inherited
codegen-backend-related variables first, and then merges
`get_cargo_coverage_env(manifest_path)` on top so workflow-level Cranelift
exports are not treated as the default coverage behaviour.

<!-- markdownlint-disable MD013 -->
```mermaid
sequenceDiagram
    actor GitHubActions
    participant run_rust_py as run_rust.py
    participant get_cargo_coverage_env
    participant _run_cargo
    participant env_unsets
    participant cargo

    GitHubActions->>run_rust_py: main(manifest_path, fmt, use_nextest, ...)
    run_rust_py->>get_cargo_coverage_env: get_cargo_coverage_env(manifest_path)
    get_cargo_coverage_env-->>run_rust_py: cargo_env
    run_rust_py->>_run_cargo: _run_cargo(args, env_overrides=cargo_env, env_unsets=...)
    _run_cargo->>env_unsets: scrub inherited backend vars
    alt env_overrides is not None
        _run_cargo->>_run_cargo: merge scrubbed os.environ with env_overrides
    else
        _run_cargo->>_run_cargo: use scrubbed os.environ unchanged
    end
    _run_cargo->>cargo: invoke cargo llvm-cov with env
    cargo-->>_run_cargo: stdout
    _run_cargo-->>run_rust_py: stdout

    opt with_cucumber_rs
        run_rust_py->>get_cargo_coverage_env: get_cargo_coverage_env(manifest_path)
        get_cargo_coverage_env-->>run_rust_py: cargo_env
        run_rust_py->>_run_cargo: _run_cargo(cucumber_args, env_overrides=cargo_env, env_unsets=...)
        _run_cargo->>env_unsets: scrub inherited backend vars
        _run_cargo->>cargo: invoke cargo test with env
        cargo-->>_run_cargo: stdout
        _run_cargo-->>run_rust_py: stdout
    end
```
<!-- markdownlint-enable MD013 -->

## Cranelift codegen backend support

The action automatically detects when a Rust repository configures the
Cranelift codegen backend in `.cargo/config.toml`, `.cargo/config`, or the
selected `Cargo.toml` profile sections. You do not need to enable a separate
input for this behaviour.

When Cranelift is detected, coverage runs set
`CARGO_PROFILE_DEV_CODEGEN_BACKEND=llvm` and
`CARGO_PROFILE_TEST_CODEGEN_BACKEND=llvm` as environment overrides before
launching `cargo-llvm-cov`. That ensures nested `cargo` processes inherit LLVM,
which is required by `-Cinstrument-coverage`. Normal non-coverage builds are
not changed by the action.

For a Cranelift-configured repository, the standard coverage invocation is
still enough:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    format: cobertura
```

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    format: cobertura
```

Known limitations:

- Profile sections in the workspace root `Cargo.toml` are only detected when
  `cargo-manifest` points to the workspace root manifest. If `cargo-manifest`
  points to a workspace member, Cranelift configured solely in the workspace
  root manifest profile will not be detected; use `.cargo/config.toml` in that
  case.
- Detection uses two approaches: `.cargo/config.toml` and `.cargo/config`
  scanning remains text/regex-based, and selected `Cargo.toml` profile
  detection also uses a lightweight text scan.

## Inputs

<!-- markdownlint-disable MD013 -->
| Name                   | Description                                                                                                                                                                                                                                                            | Required | Default                     |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | --------------------------- |
| features               | Enable Cargo (Rust) features; space- or comma-separated.                                                                                                                                                                                                               | no       |                             |
| with-default-features  | Enable default Cargo features (Rust)                                                                                                                                                                                                                                   | no       | `true`                      |
| all-features           | Pass `--all-features`. Supersedes `with-default-features`; rejected alongside a non-empty `features` list.                                                                                                                                                             | no       | `false`                     |
| all-targets            | Pass `--all-targets` so benches, examples, and every test target run under coverage.                                                                                                                                                                                   | no       | `false`                     |
| doctests               | Run `cargo test --doc` after the instrumented run, uninstrumented; the package selection applies too.                                                                                                                                                                  | no       | `false`                     |
| language               | Coverage language scope: `auto`, `rust`, `python`, or `mixed`. `auto` keeps manifest-based detection; explicit values force the scope and fail fast when its prerequisites are missing. See below.                                                                     | no       | `auto`                      |
| cargo-manifest         | Optional path to Cargo.toml if root Cargo.toml is missing                                                                                                                                                                                                              | no       |                             |
| coverage-command       | A shell command that writes the Rust report to `$GC_COVERAGE_OUTPUT` (format in `$GC_COVERAGE_FORMAT`, `lcov` or `cobertura`) in place of `cargo llvm-cov`; the ratchet, baseline and artefacts still apply. See below                                                 | no       | ''                          |
| prepare-command        | A shell command that runs once before the timed coverage step, with no wall-clock cap of its own (the job `timeout-minutes` still bounds it), so a nested build that waits for a compile slot is not charged to `cargo-wait-timeout`; empty (the default) runs nothing | no       | ''                          |
| use-cargo-nextest      | Use cargo-nextest for Rust coverage runs (default); set to `false` to use `cargo llvm-cov` directly                                                                                                                                                                    | no       | `true`                      |
| allow-no-tests         | Let a workspace with no tests report zero coverage. nextest exits 4 when it finds nothing to run, so this passes `--no-tests=pass`. Only with nextest; a repository that has tests should leave it off, or an empty test selection passes silently.                    | no       | `false`                     |
| output-path            | Output file path                                                                                                                                                                                                                                                       | yes      |                             |
| format                 | Formats: `lcov`*, `cobertura`, `coveragepy`*                                                                                                                                                                                                                           | no       | `cobertura`                 |
| with-ratchet           | Fail if coverage drops more than 1pp below baseline                                                                                                                                                                                                                    | no       | `false`                     |
| cargo-wait-timeout     | Seconds cargo may run before the watchdog kills it                                                                                                                                                                                                                     | no       | `1800`                      |
| ratchet-floor          | Coverage floor, 0 to 100: a baseline above it may fall while coverage stays at or above it (a drop over 1pp warns); 0 switches the floor off                                                                                                                           | no       | `85`                        |
| publish-baseline       | When the baseline may be published: `auto`, `always`, or `never` (no restore, ratchet or save; see "Splitting main coverage across runner providers")                                                                                                                  | no       | `auto`                      |
| baseline-artefact-name | With `with-ratchet: true`, hand the figures on as an artefact of this name, on a push to `refs/heads/main` only, whatever `publish-baseline` says                                                                                                                      | no       | empty                       |
| build-only             | Compile the instrumented test binaries and stop: no run, report, ratchet, baseline or coverage artefact                                                                                                                                                                | no       | `false`                     |
| artefact-name-suffix   | Additional suffix appended to the uploaded coverage artefact                                                                                                                                                                                                           | no       |                             |
| publish-artefact       | Upload the generated coverage report as a workflow artefact; `false` suppresses the upload                                                                                                                                                                             | no       | `true`                      |
| baseline-rust-file     | Rust baseline path                                                                                                                                                                                                                                                     | no       | `.coverage-baseline.rust`   |
| baseline-python-file   | Python baseline path                                                                                                                                                                                                                                                   | no       | `.coverage-baseline.python` |
| with-cucumber-rs       | Run cucumber-rs scenarios under coverage                                                                                                                                                                                                                               | no       | `false`                     |
| cucumber-rs-features   | Path to cucumber feature files                                                                                                                                                                                                                                         | no       |                             |
| cucumber-rs-args       | Extra arguments for cucumber                                                                                                                                                                                                                                           | no       |                             |
| extra-cargo-args       | Shell-parsed arguments passed to `cargo llvm-cov`; package selectors suppress the default `--workspace`.                                                                                                                                                               | no       |                             |
| pytest-workers         | Value passed to pytest-xdist's `-n` flag. Accepts a positive integer, `auto`, `logical`, or `""` (empty) to disable parallelism.                                                                                                                                       | no       | `auto`                      |
| python-coverage-omit   | Comma- or newline-separated glob patterns passed to Slipcover as one `--omit` value.                                                                                                                                                                                   | no       |                             |
| python-source          | Optional comma-separated Python source scope passed unchanged to Slipcover as one `--source` argument.                                                                                                                                                                 | no       |                             |
| python-version         | Interpreter for the Python coverage venv. Empty uses `UV_PYTHON`, then `.python-version`, then the `python3` on `PATH`. Its major.minor keys the Python ratchet baseline.                                                                                              | no       |                             |
| cache-provider         | Use the built-in `github` Cargo and uv caches, or `external` when the caller mounts one cache owner.                                                                                                                                                                   | no       | `github`                    |
<!-- markdownlint-enable MD013 -->

\* `lcov` is only supported for Rust projects, while `coveragepy` is only
supported for Python projects. Mixed projects must use `cobertura`.

### Upgrading

Everything described in this section is additive within `v1`. `all-features`,
`all-targets`, and `doctests` all default to off, and the ratchet baseline
cache change is internal to the action, so a workflow already on `v1` needs no
edit to keep its current behaviour. Opt in only when the coverage job must
replace a separate test job.

### Running coverage as the only test execution

`all-features`, `all-targets` and `doctests` exist so one coverage job can be a
repository's entire test run, rather than a second execution alongside a
separate test job. All three default to off, so existing callers are unaffected.

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    all-features: 'true'
    all-targets: 'true'
    doctests: 'true'
```

`all-features` takes precedence over the narrower feature inputs. It supersedes
`with-default-features`, so `--no-default-features` is not passed and a warning
is logged if the two disagree. Setting it together with a non-empty `features`
list fails the step: `--all-features` already enables everything the list could
name, and accepting both would misreport a narrower set as measured when a
wider one ran.

`all-targets` does not cover doc tests, which are a separate Cargo target kind.
`doctests` runs them afterwards through `cargo test --doc` with the same
feature selection, package selection and forwarded feature flags as the
coverage command: `--workspace` stays for an exclusion, while a package
selector replaces it, and `--exclude-from-test` becomes `--exclude`. That run
is uninstrumented and contributes no coverage, because `cargo llvm-cov`'s
nextest path cannot execute doc tests; it is there to make the doc tests fail
the job when they break.

Those are two `cargo` invocations, and this action arms the watchdog separately
for each, so a step with `doctests: 'true'` has two watchdog windows rather
than one. The cucumber.rs run is a third: when `with-cucumber-rs` is set and
`cucumber-rs-features` names a feature path, the scenarios are measured in an
invocation of their own, and a step asking for both passes has three windows.
The log prints `cargo watchdog budget: <seconds>s` once per invocation, so the
line count is the window count. Sizing the job ceiling for one window
understates it by a whole budget for every optional invocation the step asks
for, and the arithmetic that accounts for them belongs to the users' guide
rather than here.

`RUSTFLAGS` from the calling workflow is inherited by every Cargo invocation
the action makes, so a job that exports `-D warnings` gets warnings denied
throughout, including the doc-test run.

### Caching

With the default `cache-provider: github`, setup-uv retains its historical
automatic policy: its GitHub cache is enabled on GitHub-hosted runners and
disabled on self-hosted runners. The action also caches Cargo artefacts and
Python dependencies with `actions/cache`. The Cargo cache covers the
`cargo-llvm-cov` and `cargo-nextest` binaries, the Cargo registry, and the
Cargo Git index. It no longer archives the `target` tree.

Coverage builds an instrumented `target/llvm-cov-target` tree, whereas lint and
test builds use a debug or dev-fast tree built with Cranelift and linked with
mold. Archiving either tree captures one shape and invalidates on almost every
change. sccache carries the compiler output across both shapes instead, keying
entries by compiler flags so the two never collide. Whitaker run 33744418209
(coverage under `-C instrument-coverage`) and Cuprum run 33677926269
(Cranelift-built Whitaker lints) each report `Non-cacheable compilations 0`.

Coverage keeps the LLVM codegen backend because `-C instrument-coverage` has no
Cranelift equivalent, so an instrumented build cannot use the Cranelift
backend. mold remains usable as the linker for coverage builds.

The Python dependency cache stores `~/.cache/uv` except `environments-v2`, and
its key is
`<os>-<arch>-<runner environment>-py<major.minor>-py-deps-<hash of pyproject.toml>`.
`environments-v2` holds the script environments `uv run --script` builds, each
bound to the interpreter and runner that built it; warm runs that restored them
failed `uv venv --python` with exit 2 while a cold run passed (issue #547). A
restored environment built on another runner type or Python is the suspected
cause, not a confirmed one, so uv rebuilds it instead. The restore key repeats
the same prefix, so a restore never crosses a runner environment, architecture
or interpreter. A failing `uv venv` now prints uv's own error.

Set `cache-provider: external` when the caller mounts those Rust and uv cache
paths through one external cache service, such as a Namespace cache volume.
External mode disables the action's setup-uv cache and its Cargo and Python
dependency cache steps; it does not mount a replacement. The caller must mount
the external cache before dependencies are installed or coverage runs, so each
path has exactly one cache owner. Ratchet baseline restore and save remain
GitHub caches because their paths are outside the Namespace Rust and uv mounts.
They use the `actions/cache/restore` and `actions/cache/save` sub-actions
rather than the full action, so only the save step writes the baseline key.
Both halves report a bounded outcome in the log and job summary, and each is
also emitted as a fixed `metric ratchet-cache.restore=<state>` or
`metric ratchet-cache.save=<state>` line for log scrapers.

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    cache-provider: external
    output-path: coverage.xml
```

The action writes a bounded `hit`, `miss`, `disabled`, or `error` observation
for each archive cache to the workflow log and job summary. External cache hit
telemetry remains the caller's responsibility because this action does not
mount that cache.

### cargo-nextest installation

`cargo-nextest` is downloaded directly from its pinned official release rather
than through `cargo-binstall`, so a compromised or redirected download cannot
substitute an arbitrary archive: both the archive and the extracted executable
are verified against SHA-256 digests pinned in the installer script, and the
download is capped at 200 MB so a redirected or compromised endpoint cannot
fill the runner's disk before that digest check runs. When an already-verified
binary is reused, or when a fresh one is installed, its directory is prepended
to `PATH` and `GITHUB_PATH` so later steps resolve it even when `CARGO_HOME`
points somewhere non-standard; installation fails loudly if an unverified
binary would still shadow it afterwards.

The installer reports each step to the job summary as a bounded
`cargo-nextest.` metric, mirroring the Whitaker action:

```text
cargo-nextest.download=ok duration_seconds=1.204 bytes=2469093
cargo-nextest.archive-digest=ok
cargo-nextest.binary-digest=ok
cargo-nextest.install=ok
```

A reused, already-verified binary instead reports
`cargo-nextest.binary-digest=ok` and `cargo-nextest.install=reused`, without a
download or a fresh archive-digest check.

### Selecting the coverage language

By default (`language: auto`) the action infers the scope from the manifests
present: a root `Cargo.toml` means Rust, a root `pyproject.toml` means Python,
and both together mean mixed. This inference treats *any* `pyproject.toml` as a
Python project, including a configuration-only one that exists solely to hold
tooling settings (for example Ruff, Pylint, or ty) with no `[project]` table.

Set `language` explicitly to force the scope and skip that inference:

- `rust` requires a resolved Cargo manifest (root `Cargo.toml` or
  `cargo-manifest`) and **ignores** a configuration-only `pyproject.toml`.
- `python` requires a syncable `pyproject.toml` with a `[project]` table (the
  prerequisite for the action's `uv sync`).
- `mixed` requires both of the above.

Explicit values fail fast with a clear error when their prerequisites are
absent.

Use `language: rust` for a Rust repository that keeps a tooling-only
`pyproject.toml` (so `auto` would otherwise misclassify it as mixed and reject
`lcov`):

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    language: rust
    output-path: lcov.info
    format: lcov
```

## Splitting main coverage across runner providers

Ubicloud keeps its own cache store, so anything a GitHub-hosted job saves never
reaches an Ubicloud pull-request lane, and a ratchet check on the hosted job
could never fail: its restore always misses, the baseline reads as 0, and a
drop in coverage would silently lower the baseline. Three jobs avoid that:

1. **Coverage**, on a GitHub-hosted runner: `publish-baseline: never`,
   `with-ratchet: true` and `baseline-artefact-name: <name>`. It measures, runs
   no ratchet, saves nothing, and on a successful push to `refs/heads/main`
   uploads the figures as the named artefact.
2. **Baseline**, on the runner that shares the pull-request lanes' store, with
   `needs: <coverage job>` and no `if` of its own: the
   `publish-coverage-baseline` action. It restores the current baseline,
   ratchets the handed-over figure with the same comparison this action uses,
   and saves only if that passed. A figure more than the ratchet's one-point
   tolerance below the baseline fails the job and saves nothing. It compiles
   nothing. Run it under a never-overlapping concurrency group, so publications
   happen in push order.
3. **Cache warm-up**, on that same runner: this action with `build-only: true`
   and the same `features`, `all-features`, `all-targets` and
   `use-cargo-nextest` as the pull-request lane, so its compiler-cache entries
   are the ones the lane reads. Set `output-path` to any value; it is required
   but unused.

A lane with no saved baseline reads 0% and passes at any coverage, and the
floor applies only once a baseline above it has been saved. GitHub-hosted and
Ubicloud runners keep separate stores, so each kind of lane needs its own
publisher.

`build-only` compiles with `cargo nextest run --no-run` (or
`cargo test --no-run` without nextest) under the environment
`cargo llvm-cov show-env` prints and in the target directory `cargo llvm-cov`
builds in. It does not use `cargo llvm-cov --no-run`, which means "report
without running". Package selection and feature flags from `extra-cargo-args`
(`-p`, `--package`, `--exclude`, `--features`, `-F`, `--all-features`,
`--no-default-features`) are forwarded to that build, `--exclude-from-test` is
mapped to `--exclude`, and a package selector replaces its default
`--workspace`, so the warm-up compiles the same selection as the later coverage
run; other options, including report-only ones, stay with `cargo llvm-cov`. The
Baseline job and the warm-up cover Linux only: the cache key names `runner.os`.

`build-only` refuses `CARGO_LLVM_COV_TARGET_DIR`, `CARGO_LLVM_COV_BUILD_DIR` and
`CARGO_BUILD_BUILD_DIR` in the environment, and a build directory that
`cargo llvm-cov show-env` reports apart from its target directory, because a
build in other directories warms nothing. One case is not detected: a
`build.build-dir` configured to the same path as the target directory, for
which a coverage run sets its own build directory and the warm-up does not.
Leave `build.build-dir` unset in a repository that uses `build-only`.

A repository whose measuring job runs on the runner that one set of
pull-request lanes shares, and whose other lanes read a different store, does
not need `never`. The measuring job keeps `publish-baseline: auto`, ratcheting
and saving to its own store, and also sets `baseline-artefact-name`; a
**Baseline** job on the other runner publishes the same figures to the second
store.

## When the baseline is published

In the default `auto` mode the save runs only on a `push` to `refs/heads/main`.
A `workflow_dispatch` never publishes, and neither does a push to any other
branch. `publish-baseline: always` lifts those two restrictions, but never on
`pull_request` or `pull_request_target`: a pull request must not replace the
baseline it is compared against, whatever the calling workflow requests.

A dispatch is how warm-cache evidence is gathered, by re-running a workflow
over an unchanged tree; a run that publishes disturbs the generation it was
measuring, and adds a cache entry rather than replacing one, because the key
names the run. A push to a branch other than the trunk would advance the
baseline that later pull requests are measured against, which is a correctness
question rather than housekeeping.

Set `publish-baseline: always` when a repository's merges fire no `push` event,
because they land through an automerge token, or when its trunk is not called
`main`. The calling workflow is then responsible for restricting the
non-pull-request runs that should publish, since the action no longer is. Any
value other than `auto`, `always`, or `never` is refused by the action's first
step, before it restores anything, rather than being treated as `auto`: a typo
would otherwise stop publication silently and leave later runs comparing
against a baseline that had stopped advancing.

## The cargo watchdog

`cargo` is run under a watchdog that kills it after `cargo-wait-timeout`
seconds, defaulting to 1800. The watchdog is there to catch a hang, and its
budget is sized so that a build which is merely cold does not look like one.

**If your repository has not set a value, it is on 1,800 s and nothing in your
repository says so.** That is not a budget anyone chose for your suite, and it
is the state that killed a dependency bump in `rstest-bdd` with 1,894 of its
1,897 tests complete.

Choosing one is caller guidance rather than action reference, so it lives in
the users' guide, under
[Test timeouts: four tiers, outermost last](../../../docs/users-guide.md#test-timeouts-four-tiers-outermost-last):
the four-step procedure for arriving at a value, the arithmetic relating the
four timers, and the six details of it that have each been got wrong here. What
follows below is about this action: what the watchdog prints, when `cargo` runs
at all, and how to assert the ordering in a contract.

That distinction is the whole reason for the number. A lane that archives its
`target` tree runs a mostly incremental instrumented build, and a few hundred
seconds covers little more than test execution. A lane that has stopped
archiving `target` and let sccache own compiler output, which is the direction
this estate has moved, does the entire instrumented compile inside this budget
on the first run of a branch and after every cache eviction. Netsuke's first
trunk run after that change finished all 2,790 of its tests at about 512
seconds and was killed at 600, during report generation, with sccache serving
333 of 2,336 requests. Nothing was wrong with the build; it was cold.

The budget is reported before cargo starts, as
`cargo watchdog budget: <seconds>s`, and an expiry names both the budget and
how to raise it. Raise the input for a slower suite. Lower it only when a hang
must be caught sooner than the build can legitimately finish, and know that you
are trading a false failure for a faster one.

### Warming nested builds outside the budget

A suite whose tests start nested builds (`trybuild` fixture trees, a child
`cargo build`) pays for them inside the watchdog's budget, and on a busy host
the wait for a shared compile slot can outlast it. Pass `prepare-command` to
pay for them first:

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@<sha>
  with:
    prepare-command: make prepare-nested-builds
```

The command runs once before the coverage step, under `bash -euo pipefail` from
the step's working directory, with no wall-clock cap of its own: the job's
`timeout-minutes` bounds it, and `cargo-wait-timeout` does not count it. A
non-zero exit fails the step before any coverage run starts. It runs in the
job's environment, not under the instrumented flags `cargo llvm-cov` exports,
which suits builds that do not depend on them (`trybuild` strips `RUSTFLAGS`
from its child Cargo). A nextest setup script that delegates to the same target
then finds the work done and returns in seconds. It applies to Rust and mixed
projects and is skipped for a `build-only` run.

When it expires, the step prints:

```text
::error::cargo did not exit within <budget>s; killing. This is a budget, not a
detected hang: raise the cargo-wait-timeout input, or
RUN_RUST_CARGO_WAIT_TIMEOUT, if the build is legitimately slower. A cold
sccache store makes the first run on a branch compile everything inside this
budget.
```

Take that at its word. Nothing was detected as hung. A budget expired, and on a
cold compiler cache that is the expected outcome rather than a symptom.

### Sizing the budget against the timers around it

The watchdog is one of four timers that can end a test run, and it is the one
nobody expects, because nothing in a caller's `.config/nextest.toml` mentions
it. They only work if each sits above the one inside it, and comparing the
configured numbers is not enough, because the four clocks do not start together
and do not cover the same work.

That arithmetic, the four-step procedure for arriving at a value, and the six
details of it that have each been got wrong in this estate are caller guidance
and live in the users' guide, under
[Test timeouts: four tiers, outermost last](../../../docs/users-guide.md#test-timeouts-four-tiers-outermost-last).
They are stated once, there, because a second copy here would drift from the
contract that enforces them. That includes the term for the report phase this
action's own invocation spends after nextest stops, and the count of watchdog
windows a step arms.

The part that belongs to this action is what its own budget covers. A run that
hits the global timeout does not stop instantly on Linux or macOS, and the
watchdog is still running through that termination. One run is not a
measurement of the cold case, it is the coldest run seen so far, and the
difference matters: `rstest-bdd`'s allowances were sized three times from
successive "cold" runs of 22, 30 and finally 42 minutes, each of which had
looked like the worst until the next one arrived. Take the allowance from the
worst run in the sample and say how many runs that sample held.

### Asserting the ordering

A comment goes stale; a contract does not. Consumers that carry this mechanism
assert the ordering by value, and several details of that shape are worth
copying rather than reinventing.

**Check that `cargo` runs at all before comparing anything to the watchdog.**
The action detects the project's language and gates every Rust step on it, so a
caller with no root `Cargo.toml` never invokes `cargo` and the watchdog and
both nextest tiers are inert however its lanes are configured. This
repository's own coverage lanes are that case: their 30 minute ceiling equals
the 1,800 second default, which is the inverted shape, and it means nothing
because no `cargo` runs. A rule that compares the two numbers without checking
the precondition reports that as a defect. What is worth asserting there is the
precondition itself, so that adding the manifest, a change about packaging,
fails until the budgets are set;
`tests/workflows/test_coverage_timeout_tiers.py` in this repository is that
assertion.

**Read the watchdog from the step, then the job, then the workflow**, as GitHub
resolves it. stilyagi sets the value at workflow level, so a contract reading
only the job found nothing and would have reported every lane as inheriting the
default, which is exactly backwards.

**Assert an absent tier rather than assuming it.** A caller that passes
`use-cargo-nextest: 'false'`, or does not use this action at all, has no
per-test and no whole-run budget. That is a coherent shape, and turning nextest
on introduces both tiers at once with nothing setting either. A contract that
fails on the input change is what makes the guide move with it. Where a tier is
missing rather than declined, say so as a gap and bind the value the moment one
appears, so it lands above and below the right neighbours rather than merely
somewhere.

**Enumerate every step that invokes this action**, not only the steps that
already set a budget. A contract that reads the variable where it finds it will
pass when a step loses its override, and that step silently inherits the 1,800
second default.

**Compare the job ceiling per job**, not against the tightest `timeout-minutes`
in the file. An unrelated job's ceiling has nothing to say about the coverage
lane's, and comparing them either fails an honestly sized job or forces
unrelated budgets to move together.

Take the termination allowance from `slow-timeout.grace-period` where a
repository sets one, rather than assuming the ten-second default. Scan both
`*.yml` and `*.yaml`: a coverage lane in the other extension would otherwise
inherit the default without failing anything.

One portability note, because this contract gets copied. Module-level
annotations are evaluated at import below Python 3.14 and deferred from 3.14
onwards, so a `Path` used in a module constant's annotation must be imported at
runtime in a repository on the older baseline, and may live in a type-checking
block in one on the newer.

`RUN_RUST_CARGO_WAIT_TIMEOUT` takes precedence over the input, for a caller
setting one budget at job level across several steps. The action passes the
input to the script under its own name rather than as that variable, so a step
does not clobber a job-level budget with this input's default.

A source that is empty, or contains only whitespace, counts as unset and falls
through to the next one, then to the default. An action input a caller does not
set arrives as an empty string rather than an absent variable, so this is the
ordinary case, not an edge one.

A source that does name a value must name a finite number of seconds greater
than zero. A watchdog that cannot expire is not a watchdog: a `nan` budget
never fires, an infinite one falls through to the platform's own timeout, and a
non-positive one kills a healthy build at once. Anything else is refused before
cargo is spawned, naming the source that supplied it.

## Outputs

| Name   | Description                                     |
| ------ | ----------------------------------------------- |
| file   | Path to the generated coverage file             |
| format | Format of the coverage file                     |
| lang   | Detected language (`rust`, `python` or `mixed`) |

## Example

```yaml
- name: Check out the repository
  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    format: cobertura
```

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    format: cobertura
```

For a single feature:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    features: logging
```

For multiple features:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    features: logging tracing
    with-default-features: false
```

Comma-separated feature list:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    features: logging,tracing
```

Enable ratcheting:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    with-ratchet: true
```

The ratchet compares the current coverage against a stored baseline within a
provisional symmetric ±1 percentage-point dead-band. Coverage within one
absolute percentage point of the baseline is treated as noise: the run passes
and the baseline is held. A drop of more than one point below the baseline
fails the run; a rise of more than one point above the baseline advances the
baseline. Under the default `publish-baseline: auto`, only a push to
`refs/heads/main` persists the advanced baseline to the Actions cache; every
run restores it, so the baseline tracks the latest trunk coverage.

### A caller-supplied coverage command

`coverage-command` is for a repository whose suite a bare
`cargo llvm-cov --workspace` cannot measure: crates excluded from the test run,
several passes composed into one report, a test driver, or per-target compiler
flags. The caller owns the instrumented run; the action keeps everything after
it. The command runs under `bash -euo pipefail` from the step's working
directory (the checkout root unless the caller changes it), receives the report
path in `GC_COVERAGE_OUTPUT` and the format in `GC_COVERAGE_FORMAT`, and must
leave a non-empty report of that format (`lcov` or `cobertura`) there.
`cargo-wait-timeout` bounds it. The percentage, the ratchet (`with-ratchet`,
`ratchet-floor`), the baseline, the artefact and the baseline hand-over all
behave as for the built-in run. `features`, `all-features`, `all-targets`,
`doctests`, `extra-cargo-args`, `with-cucumber-rs` and `build-only` are refused
with the command, because it would ignore them; `format` other than `lcov` or
`cobertura` is refused, because the action reads the percentage from the
report. The Python half of a mixed project is not affected.

The `ratchet-floor` input (a number from 0 to 100 with at most two decimal
places, default `85`) relaxes this for a baseline above the floor. There the
run passes whenever coverage is at or above the floor, even after a drop of any
size, and the baseline is set to the current figure, up or down. A drop of more
than one point below the baseline raises a `::warning` annotation titled with
the language, and passes. Coverage below the floor fails. A baseline at or
below the floor (exactly 85 included) keeps the dead-band ratchet above. Rust
and Python are judged separately. Set `ratchet-floor: 0` to switch the floor
off and get exactly the previous behaviour, with one deliberate correction:
figures are now compared as exact decimals, so a drop of exactly one point
(64.01 to 63.01) passes, where binary floating-point error previously made it
fail. `publish-coverage-baseline` takes the same input and applies the same
rule.

Enable cucumber-rs:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    with-cucumber-rs: true
    cucumber-rs-features: tests/features
    cucumber-rs-args: "--tag @ui"
```

Disable cargo-nextest:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    use-cargo-nextest: false
```

Exclude crates from Rust workspace coverage:

```yaml
- name: Check out the repository
  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    extra-cargo-args: >-
      --exclude rustc-proxy
      --exclude dylint-ui-fixture
```

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    extra-cargo-args: >-
      --exclude rustc-proxy
      --exclude dylint-ui-fixture
```

Measure a single crate instead of the whole workspace:

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    extra-cargo-args: --package coverage-helper
```

The action passes `--workspace` by default so that `--exclude` has a package
set to refine. When `extra-cargo-args` contains a package selector (`-p`,
`-p<crate>`, `--package`, or `--package=<crate>`), the default `--workspace` is
omitted so the selection narrows the run. Without that suppression, Cargo would
build and report the whole workspace regardless of `--package`.

Do not include a bare `--` in `extra-cargo-args`; the action owns that argument
boundary and its report flags. Use `cucumber-rs-args` for cucumber test-runner
options.

Run pytest serially (disable pytest-xdist):

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    pytest-workers: ""
```

### Source-scoped Python coverage

Set `python-source` when a Python project contains multiple importable trees
but only one should contribute to the coverage report. The value is passed
unchanged as one Slipcover `--source` argument; comma-separated paths remain a
single source-scope value. Empty and whitespace-only values keep Slipcover's
default source discovery.

For example, scope coverage to the application and migration packages:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    python-source: episodic,alembic
```

For a repository whose Python package is rooted at `lading`, use:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    python-source: ./lading
```

The scope is an inclusion boundary, not an omission filter. It keeps
third-party packages installed in a foreign virtual environment's
`site-packages` directory out of instrumentation, even when uv selects that
environment while starting the coverage tool. Name project source directories
such as `femtologging`; do not include `tests` unless test files are
deliberately part of the measured product source.

Slipcover splits the value on commas and strips nothing, so each entry is
checked exactly as Slipcover will read it. An empty or whitespace-only entry
(for example, `femtologging,,generated`) is refused, as is an entry with
surrounding whitespace: `femtologging, generated` names a directory whose name
begins with a space, which Slipcover would never find, so write the list
without spaces around the commas. Any entry that does not resolve inside the
repository is refused too: an absolute path, a path that escapes through `..`,
or a symlink pointing outside the repository. The action names the offending
entries and exits before creating the coverage environment or starting the
coverage subprocess.

### Coverage interpreter

The Python coverage venv is built on an interpreter the action resolves
explicitly: the `python-version` input, then `UV_PYTHON`, then the first entry
of `.python-version`, then the `python3` on `PATH` (the one
`actions/setup-python` installs). The run logs which rule chose it. Its
major.minor is part of the Python ratchet baseline key, so moving to a new
Python starts a fresh baseline rather than failing pull requests against a
figure measured on the old one.

The chosen interpreter must satisfy the project's `requires-python`: the
resolver does not read it, and `uv sync` refuses an interpreter outside it. Set
up a Python the project accepts.

```yaml
- uses: actions/setup-python@v5
  with:
    python-version: '3.13'
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    python-version: '3.13'
```

### Parallel Python tests via pytest-xdist

Python coverage runs through `pytest-xdist` by default
(`pytest-workers: auto`), and slipcover 1.0.18+ merges the per-worker coverage
transparently. Set `pytest-workers` to a positive integer for a fixed worker
count, to `logical` to use the logical central processing unit (CPU) count, or
to `""` to keep the historical serial behaviour.

Set `python-coverage-omit` to a comma-separated list or a multiline YAML
string, for example `"*/tests/*,*/generated/*"`. Empty values leave `--omit`
unset. Set `pytest-workers: ""` for reliable exclusions on Slipcover 1.0.18.

> [!WARNING]
> **Co-located tests + `--omit` regression in slipcover xdist workers.**
> slipcover 1.0.18's xdist plugin does not propagate `--omit` to worker
> processes. Projects that lay tests **inside** the source package (e.g.
> `mypkg/unittests/test_*.py`, relying on
> `--source=./mypkg --omit="*/unittests/*"`) will see their reported line-rate
> drop sharply once xdist is enabled because the co-located test files are
> reported at 0% coverage. The production-code coverage values themselves are
> unchanged; only the omit list is dropped on the worker side. Projects that
> keep tests **outside** the source package (e.g. `tests/` next to
> `src/mypkg/`) are unaffected. Projects that rely on `--omit` to exclude
> in-package tests should either move the tests out of the package or set
> `pytest-workers: ""` until the upstream plugin is fixed.

Use a nested Cargo manifest:

```yaml
- uses: ./.github/actions/generate-coverage
  with:
    output-path: coverage.xml
    cargo-manifest: rust-toy-app/Cargo.toml
```

The action prints the current coverage percentage to the log. When
``with-ratchet`` is enabled and a baseline file is present, the previous
percentage is shown as well.

Coverage reports are archived as workflow artefacts named
``<format>-<job>-<index>-<os>-<arch>`` by default. When `artefact-name-suffix`
is provided, the suffix is appended after the `<os>-<arch>` segment. This
prevents collisions across matrix jobs and distinguishes runs on different
platforms. `output-path` and `artefact-name-suffix` reach the step that
composes the name as command-line arguments, carried in `GC_`-prefixed
variables rather than ones named after the input. The prefix matters because
nektos/act exports composite inputs under their dashed names, so an
`INPUT_*`-named variable would sit beside act's own copy of the same input and
an `INPUT_*` lookup would match one input twice.

The archive step always runs, including after a ratchet gate trips, so a
coverage report is captured even for a failing run. The name is computed by a
step that also always runs; if that step cannot compute one, the archive falls
back to a run-scoped ``coverage-<job>-<index>-<run-id>`` name. This ensures a
failing run surfaces its real error (for example, "Coverage decreased") rather
than a confusing empty-artefact-name error from the upload.

Set `publish-artefact: false` to suppress the upload entirely. A caller uses
this when it owns publication itself, or when a job must not publish the report
at all — for example a pull-request job that only needs the local ratchet and
whose repository forbids coverage artefacts on pull-request-reachable
workflows. The file is still generated on the runner and remains readable by
any later step in the same job; this input controls publication, not generation.

Developer-facing design notes, including the rationale for Cranelift coverage
environment overrides, are available in
[`docs/generate-coverage-design.md`](../../../docs/generate-coverage-design.md).

Release history is available in [CHANGELOG](CHANGELOG.md).
