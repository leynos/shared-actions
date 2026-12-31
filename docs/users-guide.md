# Users' Guide: Rust Caching, Rust Flags, CodeScene Coverage, and Install Nixie

This guide explains cache ownership and the `rustflags` inputs exposed by the
`setup-rust` and `rust-build-release` composite actions, and the CodeScene
coverage modes provided by `upload-codescene-coverage`. It covers why these
inputs and modes exist and how to configure them for common scenarios. It also
documents how to use the `install-nixie` action.

## Related documents

- [Rust Build and Release Pipeline design](./rust-build-release-pipeline.md)
  – see "3.1.3 Caller-Controlled `RUSTFLAGS`" for the underlying design
  rationale and implementation notes.
- [`setup-rust` README](../.github/actions/setup-rust/README.md) – full input
  and output tables.
- [`rust-build-release` README](../.github/actions/rust-build-release/README.md)
  – full input and output tables.
- [`generate-coverage` README](../.github/actions/generate-coverage/README.md)
  – full input and output tables.
- [`install-whitaker` README](../.github/actions/install-whitaker/README.md) –
  installer input and cache details.
- [`install-mdtablefix` README](../.github/actions/install-mdtablefix/README.md)
  – platform support, cache ownership, and the pinned `cargo-binstall`.
- [`install-makeutil` README](../.github/actions/install-makeutil/README.md) –
  inputs, outputs, verification and cache behaviour.
- [`install-prover-tools` README](../.github/actions/install-prover-tools/README.md)
  – Kani, Verus and Z3 through a pinned `rust-prover-tools` revision.
- [Migrating to verified prebuilt CI tools](./migrating-to-verified-prebuilt-tools.md)
  – upgrade guidance for the `install-whitaker` and `generate-coverage`
  verified prebuilt tool installation.
- [Declining the job-wide sccache wrapper](./migrating-to-the-export-rustc-wrapper-input.md)
  – the `export-rustc-wrapper` input and `sccache-path` output of `setup-rust`.
- [Migrating to `sccache-report`](./migrating-to-sccache-report.md)
  – replacing a handwritten `sccache --show-stats` step with the fallback-aware
  action.
- [Scoping the `cv005-contracts` lane-upload rule](./migrating-cv005-contracts-lane-upload-scope.md)
  – which `upload-artifact` steps `coverage.lane-hardening` judges, and the
  0.2.0 upgrade notes.
- [Adding CI telemetry to a job](./migrating-to-ci-telemetry.md) – the
  `ci-telemetry-start` and `ci-telemetry-finish` pair.
- [Migrating to `install-clang-lld`](./migrating-to-setup-rust-clang-lld.md)
  – replacing a handwritten `apt-get install clang lld` step with
  `setup-rust`'s input.
- [`linux-packages` README](../.github/actions/linux-packages/README.md)
  – package inputs and the `additional-files` mapping format.
- [Migrating to `additional-files` in `linux-packages`](./migrating-to-linux-packages-additional-files.md)
  – add extra package payload such as shell completions.
- [Migrating to `macos-package` `additional-files`](./migrating-to-macos-package-additional-files.md)
  – shipping shell completions and other extra payload files in the package.
- [Migrating to `extra-cargo-args` in `generate-coverage`](./migrating-to-generate-coverage-extra-cargo-args.md)
  – scope Rust coverage to the crate set a workspace's CI actually tests.
- [`validate-linux-packages` README](../.github/actions/validate-linux-packages/README.md)
  – the full input table and sandbox store guidance.
- [Migrating to registry image refresh in `validate-linux-packages`](./migrating-to-validate-linux-packages-image-refresh.md)
  – the new `refresh-base-images` default and its opt-out.
- [Migration guide: v1.2.2 to v1.3.0](./v1-3-0-migration-guide.md) – adopting
  the opt-in mutation environment preflight that runs before mutmut and
  cargo-mutants.
- [`report-scheduled-failure` README](../.github/actions/report-scheduled-failure/README.md)
  – complete callers, inputs and outputs, and how to adopt an existing issue.

## Node.js 24 action dependencies

`setup-rust` pins its Node.js-backed cache, sccache and MSYS2 dependencies to
revisions that support the GitHub Actions Node.js 24 runtime. This removes the
Node.js 20 deprecation warnings without changing the action's inputs or cache
configuration. See the
[`setup-rust` README](../.github/actions/setup-rust/README.md) for the pinned
revisions and current cache behaviour.

## `setup-rust` and sccache

On a non-release event with `use-sccache` enabled, `setup-rust` installs
sccache and exports `RUSTC_WRAPPER` naming it. That export matters: the sccache
action itself exports only `SCCACHE_PATH`, and Cargo routes compilation through
sccache only when `RUSTC_WRAPPER` is set, so before this a caller who did not
set the wrapper had sccache installed and never used.

A `RUSTC_WRAPPER` the caller has already set is left alone, including a
deliberately empty value, and the action says so in a notice. If `SCCACHE_PATH`
is absent the step fails rather than continuing silently, because continuing
would restore exactly the uncached build this exists to prevent. sccache
statistics are zeroed after the export, so a later `sccache --show-stats`
measures the caller's own build; if zeroing fails the wrapper still stands and
the action warns.

Each run reports one bounded `metric setup-rust.sccache.wrapper=<state>` line,
over `exported`, `not-exported` (`export-rustc-wrapper` is not `true`),
`caller-set`, and `missing-sccache-path`.

The action also selects the cache backend before sccache starts, and it selects
by runner. Without a backend sccache writes to local disk, which nothing
persists between jobs, so the wrapper would cost time and return an empty cache
on every run.

- **Ubicloud.** When the runner's cache URL names a private address literal and
  a runtime token is present, the action publishes the Ubicloud cache proxy's
  credentials itself and selects `ubicloud`. No
  `export-ubicloud-cache-credentials` step is needed before `setup-rust`; a job
  that still calls it first is harmless, and its exported credentials are
  recognized rather than exported again.
- **GitHub-hosted.** Any other runner selects `local` disk, and the action
  caches the directory itself: it restores the default branch's saved directory
  on every run and saves a new one only on a push to the default branch. A
  caller that wants GitHub's cache service instead sets
  `SCCACHE_GHA_ENABLED: 'true'`, which then reports `github`.
- **Local.** Under nektos/act, or on a runner with no cache service at all, the
  action selects `local` disk rather than failing the build.

Caller settings take precedence. An explicit `SCCACHE_GHA_ENABLED` (or
`SCCACHE_GHA_VERSION`) is left alone, `false` and an empty value included, so a
workflow that sets it at job level keeps its own value and needs no change.
Failing that, a caller-set `SCCACHE_DIR` leaves sccache on that directory, and
the action caches none of it. `SCCACHE_DIR` therefore selects local disk only
when `SCCACHE_GHA_ENABLED` is unset. Caches do not cross between Ubicloud's
proxy and the hosted arm's cache. A job with a fork fallback runs on Ubicloud
on the default branch, so it saves nothing for the hosted arm, and a fork's
pull request starts cold.

The selection is the `cache-backend` output (`ubicloud`, `github` or `local`,
and empty when sccache is not in use) and the line
`metric setup-rust.sccache.backend=<ubicloud|github|local>`. To confirm it took
effect, `sccache --show-stats` reports a `ghac` cache location on Ubicloud, and
`Local disk` naming `${{ runner.temp }}/sccache` on a GitHub-hosted runner.

A job that must have a particular backend says so with `expect-cache`:

```yaml
- uses: leynos/shared-actions/.github/actions/setup-rust@<sha>
  with:
    # This job runs only on Ubicloud and has no fork fallback, so a missing
    # proxy should fail it rather than fall back to local disk.
    expect-cache: ubicloud
```

`expect-cache` takes `ubicloud`, `github` or `any`, and defaults to `any`,
which never fails for want of a backend. Leave it at `any` on a job with a fork
fallback: the fork's run is meant to take whatever the GitHub-hosted runner
offers. The setting applies only when sccache is in use.

The action starts the sccache server too, in a `run:` step of its own that is
the last of its sccache steps. sccache reads its cache configuration once, when
the server starts, and never rebinds it, so every export that could change the
answer has to come first. Because the server is fresh its counters begin at
zero, and a later `sccache --show-stats` measures your build alone. If you set
`RUSTC_WRAPPER` yourself, or ran `setup-rust` earlier in the same job, the step
leaves your server running rather than restarting it and losing its counters.
The outcome is reported as
`metric setup-rust.sccache.server=<started|started-stats-not-zeroed|start-failed|caller-set|missing-sccache-path>`.

The server gets a 60 s startup timeout instead of sccache's fixed 10 s, which
the backend probe on Ubicloud intermittently outlasts. sccache reads that
timeout only from a config file, so the step writes one under `RUNNER_TEMP` and
exports it as `SCCACHE_CONF`. If the caller already names a config, the step
keeps its contents and places the timeout ahead of them; a root
`server_startup_timeout_ms` set by the caller, bare or quoted, wins, and the
same name nested under a table header or inside a multi-line string does not
count. A comment or a one-line string that merely mentions a multi-line
delimiter opens nothing. The merged copy is private to the runner account.
Which branch decided the timeout is reported as
`metric setup-rust.sccache.timeout=<caller|merged|default>`: `caller` means the
caller's own root timeout was kept, `merged` means 60,000 ms was prepended to
the caller's config, and `default` means the step used the default config alone.

A cache is an optimization, so a server that still will not start does not fail
the job. The step clears `RUSTC_WRAPPER`, Cargo compiles without the cache, and
the fallback is visible three ways: a warning annotation titled
`sccache-fallback`, the line `sccache: FALLBACK (cache disabled for this job)`
in the job summary, and the `sccache-status` output, `fallback` here and
`started` on a healthy start (empty when the action started no server). A later
step can act on the output:

```yaml
- name: Note an uncached build
  if: steps.setup.outputs.sccache-status == 'fallback'
  run: echo "this job is compiling without the compiler cache"
```

This adds an output and changes a failure into a warning; no input changes, so
existing callers need do nothing. A caller that itself runs
`sccache --show-stats` after the build should skip it when the status is
`fallback`, since a server that never started has no statistics: with no server
`sccache --show-stats` prints empty defaults rather than starting one. The
command that does start a server when none is running is
`sccache --zero-stats`, so a caller that zeroes the counters itself after a
failed start can see it fail.

Some exports have to be put back rather than made, and that is the reason
`use-sccache: 'true'` used to be unusable on Ubicloud. The last thing
`mozilla-actions/sccache-action` does is write `ACTIONS_CACHE_SERVICE_V2=on` to
`GITHUB_ENV`, along with the runner's own `ACTIONS_RESULTS_URL` and
`ACTIONS_RUNTIME_TOKEN`. On a GitHub-hosted runner that is what you want. On
Ubicloud the v2 flag overrode the empty value
`export-ubicloud-cache-credentials` published, and the proxy serves v1, so
every write went to a service that was not holding the cache: Chutoro's
Ubicloud lane recorded 164 write errors out of 301 requests.

`setup-rust` now reads all three before those steps and writes back any that
changed, reporting
`metric setup-rust.sccache.cache-service=<restored|unchanged|absent>` and the
same over `results-url` and `runtime-token`. Only the flag does harm today; the
other two are tracked because they are the sccache-action's to change. **If you
never set a variable, the action's value stays**, including the `on` that suits
a GitHub-hosted runner.

So leave `use-sccache: 'true'` on either kind of runner. On Ubicloud
`setup-rust` publishes the proxy credentials; on a GitHub-hosted runner it owns
a local sccache directory and its cache, as described under
[Rust cache ownership](#rust-cache-ownership).

### Downloads that are retried

A failed download of `cargo-binstall`, of nFPM, or of the manifest that
`setup-rust` checks for an OpenBSD target, is tried up to three times, with
pauses of 2 and 4 seconds. A lasting failure still fails the step. No input
changes this.

### Declining the job-wide wrapper

`setup-rust` exports `RUSTC_WRAPPER` to the whole job, so every later step
inherits it, including a root lane run through `sudo -E` (root's `rustc` cannot
write through the runner-owned sccache server and fails with "Permission
denied") and nested cargo builds such as trybuild fixtures. The second cost is
measured: on pg-embed-setup-unpriv #314 (run 36998858912), dropping
`RUSTC_WRAPPER=sccache` from the two test steps took the trybuild UI tests from
timeouts over 360 s to 91-102 s (unprivileged lane) and 136-148 s (root lane),
with 799 of 799 tests passing. A repository with trybuild or other nested-cargo
tests should therefore not export the wrapper job-wide. Two ways to decline it:

- **For the whole job:** set `export-rustc-wrapper: 'false'`. The server still
  starts and `SCCACHE_PATH` stays exported; the `sccache-path` output (set once
  the server has started, so empty after a fallback; gate any use of it on
  `sccache-status`) names the binary, and the job wraps only the commands that
  should use it, for example
  `RUSTC_WRAPPER="${{ steps.setup.outputs.sccache-path }}" cargo build`, where
  `setup` is the `id` set on the `setup-rust` step.
- **For one step:** keep the default and set `RUSTC_WRAPPER: ''` in that step's
  `env:` (an empty value counts as unset for Cargo). For a root lane, put it
  inside the `sudo` command: `sudo -E env RUSTC_WRAPPER= make test`.

The default is unchanged, so existing callers need do nothing. A
`RUSTC_WRAPPER` the caller already set is never overridden, whichever way the
input is set.

### Reading sccache's statistics after the build

When the server fell back to an uncached build (`sccache-status` is
`fallback`), it never started and has no statistics: `sccache --show-stats`
prints empty defaults instead of starting one, so an unguarded report publishes
a table of zeros for an uncached job. A step that reports statistics, or runs a
health check on them, should call the
[`sccache-report`](../.github/actions/sccache-report) action after the build,
under `if: always()`, rather than call `sccache --show-stats` itself:

```yaml
- id: sccache
  if: always()
  uses: leynos/shared-actions/.github/actions/sccache-report@<sha>
  with:
    status: ${{ steps.setup-rust.outputs.sccache-status }}
    backend: ${{ steps.setup-rust.outputs.cache-backend }}
- name: Check sccache health
  if: ${{ !cancelled() && steps.sccache.outputs.reported == 'true' }}
  env:
    STATS_FILE: ${{ steps.sccache.outputs.stats-file }}
  run: python3 scripts/check_sccache_health.py "$STATS_FILE"
```

It prints the statistics, writes them as text and JSON, adds them to the job
summary under the backend `setup-rust` chose, and stands down with a notice and
`reported=false` on a fallback (or when sccache is absent). A health check
conditions on `reported`, so a fallback run stays green with the
`sccache-fallback` annotation as its evidence.

### Reserved `ACTIONS_*` variables, once

The rule behind all of this is worth stating once, because it is not written
down anywhere in GitHub's documentation and it has now cost this estate two
issues, [#433](https://github.com/leynos/shared-actions/issues/433) and
[chutoro #244](https://github.com/leynos/chutoro/issues/244).

The runner hands `ACTIONS_CACHE_URL` and `ACTIONS_RUNTIME_TOKEN` to
*JavaScript* action steps and to nothing else. Neither a workflow `run:` step
nor a composite action's `run:` step sees them, which is why
`export-ubicloud-cache-credentials` is a JavaScript action: it reads them where
they exist and republishes them through `GITHUB_ENV`, where a shell step can
read them.

What the runner does not do is take them back. Measured on
`ubicloud-standard-2`, a composite action's `run:` step and a workflow `run:`
step read exactly the same values at every position in a job, before and after
that export, and a server started from either bound the proxy. Nothing is
re-injected or overridden.

So when a value published through `GITHUB_ENV` turns out wrong later in a job,
the cause is a step that wrote `GITHUB_ENV`, not the runner. Any JavaScript
action can do that with `core.exportVariable`, and one that touches a reserved
`ACTIONS_*` name will silently outrank whatever a caller exported earlier. Look
for the write before assuming the platform.

## `setup-rust` and the mold linker

Set `install-mold: 'true'` to have `setup-rust` install the mold linker on a
Linux runner. It is opt-in and off by default.

- **What is installed.** mold 2.41.0, or the release named by `mold-version`,
  for x86_64 or aarch64. Only versions whose SHA-256 the action records are
  accepted, and the archive is checked against that digest before anything is
  unpacked. `mold` and `ld.mold` are then on `PATH` for the rest of the job.
- **Failure.** An unrecorded version, an unsupported architecture, a failed
  download, a digest mismatch or a binary reporting another version fails the
  job. Nothing is put on `PATH`, and the step prints
  `metric setup-rust.mold=failed` with one
  `metric setup-rust.mold.failure=<category>` line.
- **Reuse.** The verified tree is kept in the runner's tool cache under the
  version and digest. A second call in the same job, or a call on a runner
  whose tool cache persists, reports `cached` and downloads nothing. A cached
  tree that has lost `ld.mold` or no longer runs is reinstalled.
- **macOS and Windows.** A notice and `mold-status: skipped`, never an error,
  so a matrix can pass the input to every leg.
- **Outputs.** `mold-status` (`installed`, `cached` or `skipped`, and empty
  when the input is not `true`) and `mold-version`.

The action sets no linker flag. Select mold in the project's
`.cargo/config.toml`, and set `rustflags: ''` so the action's default
`-D warnings` is not exported as `RUSTFLAGS`, which Cargo would take in
preference to the configuration file:

```toml
[target.x86_64-unknown-linux-gnu]
rustflags = ["-D", "warnings", "-C", "link-arg=-fuse-ld=mold"]

[target.aarch64-unknown-linux-gnu]
rustflags = ["-D", "warnings", "-C", "link-arg=-fuse-ld=mold"]
```

```yaml
- uses: leynos/shared-actions/.github/actions/setup-rust@<sha>
  with:
    install-mold: 'true'
    rustflags: ''
```

## `setup-rust` and clang/lld

Set `install-clang-lld: 'true'` to have `setup-rust` install `clang` and `lld`
on a Linux runner via `apt`. It is opt-in and off by default.

- **What is installed.** `clang` and `lld` from the runner's own Ubuntu
  archive (`apt-get update`, then
  `apt-get install --yes --no-install-recommends clang lld`). Unlike
  `install-mold`, no version is pinned and no digest is checked.
- **Failure.** The step verifies that `clang` and `ld.lld` are on `PATH` after
  the install and fails with a clear `::error::` if either is missing.
- **macOS and Windows.** A notice and `clang-lld-status: skipped`, never an
  error, so a matrix can pass the input to every leg.
- **Outputs.** `clang-lld-status` (`installed` or `skipped`, and empty when
  the input is not `true`).

The action sets no linker flag. Select clang and lld explicitly, for example to
link an instrumented coverage build with `lld` for `llvm-tools`/coverage
compatibility:

```yaml
jobs:
  coverage:
    # job-level env: every step, including setup-rust's own toolchain
    # install, sees the linker selection.
    env:
      CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER: clang
      RUSTFLAGS: -C link-arg=-fuse-ld=lld
    steps:
      - uses: leynos/shared-actions/.github/actions/setup-rust@<sha>
        with:
          install-clang-lld: 'true'
```

## CI telemetry

`ci-telemetry-start` and `ci-telemetry-finish` measure how much of its runner a
job used and print one record for the central CI observability collector, so
that runner size is a dashboard query rather than a spot check. Use them in a
job whose runner you may want to right-size.

```yaml
steps:
  - uses: actions/checkout@<sha>
  - uses: leynos/shared-actions/.github/actions/ci-telemetry-start@<sha>
  - run: make test
  - uses: leynos/shared-actions/.github/actions/ci-telemetry-finish@<sha>
    if: always()
```

Start goes after checkout and samples CPU, memory and free disk every 10
seconds. Finish goes last and must carry `if: always()`: a failed or cancelled
job is the one you most want to see. It prints exactly one
`DF12_CI_TELEMETRY {json}` line and a summary table. Start takes
`interval-seconds` (default `10`) and `disk-path` (default `.`). Finish takes
two optional inputs for sccache, `sccache-status` (default empty, inferred) and
`sccache-stats-file` (default `sccache-stats.json`), and has two outputs,
`record-path` and `sampler`.

The record has the average, 95th-percentile and maximum busy cores, core
seconds, efficiency (core-seconds over wall time times `nproc`), the fraction
of samples above 90% utilization, the steal fraction, peak memory and the
smallest free disk. Steal is time the job wanted and the hypervisor withheld;
it is reported on its own and is not counted as busy. `nproc` is what the
machine presented, never derived from a runner label.

With sccache, pass `setup-rust`'s `sccache-status` output to finish through its
`sccache-status` input, and call `sccache-report` first if you want the
statistics from its file; a custom path goes in `sccache-stats-file`:

```yaml
- id: sccache
  uses: leynos/shared-actions/.github/actions/sccache-report@<sha>
  if: always()
  with:
    status: ${{ steps.setup-rust.outputs.sccache-status }}
- uses: leynos/shared-actions/.github/actions/ci-telemetry-finish@<sha>
  if: always()
  with:
    sccache-status: ${{ steps.setup-rust.outputs.sccache-status }}
    sccache-stats-file: sccache-stats.json
```

The record then carries the hit and miss counts, the hit and cacheable ratios,
backend errors and the cache backend kind, read from the file `sccache-report`
wrote (or from sccache itself when that file is absent). A job whose sccache
server fell back to an uncached build carries null counts rather than zeros, so
it never reads as a healthy idle cache.

To measure the test phase on its own, call `sccache-report` a second time right
after the build, writing to its own files, and keep the final call after the
tests. sccache's counters are cumulative from the server's start, so finish
subtracts the post-build snapshot from the final statistics:

```yaml
- run: cargo build --workspace --tests
- uses: leynos/shared-actions/.github/actions/sccache-report@d26e53630893c942af44eb3db7efd4fcbe0c8093
  with:
    status: ${{ steps.setup-rust.outputs.sccache-status }}
    stats-file: sccache-stats-build.json
    text-file: sccache-stats-build.txt
    summary: 'false'
- run: cargo nextest run --workspace
- uses: leynos/shared-actions/.github/actions/ci-telemetry-finish@d26e53630893c942af44eb3db7efd4fcbe0c8093
  if: always()
  with:
    sccache-status: ${{ steps.setup-rust.outputs.sccache-status }}
    sccache-build-stats-file: sccache-stats-build.json
```

The `sccache-build-stats-file` input names the snapshot. It defaults to
`sccache-stats-build.json`, so pass it only when the post-build call writes
elsewhere. With no such file the test-phase fields stay null.

The record then also carries `sccache_test_hits`, `sccache_test_misses`,
`sccache_test_compile_requests` and `sccache_test_hit_ratio` (all null without
the snapshot, a started server or counters that did not reset) and
`sccache_test_problem` (`counter-reset`, `snapshot-invalid`,
`snapshot-unreadable` or `snapshot-shape`). The fields are additive to schema 1.

Finish also judges the record against thresholds and warns; it never fails the
job. The `thresholds` input says where they apply: `main-push` (the default: a
push to the default branch, which is warm by construction), `always` or
`never`; any other value draws a configuration warning and judges nothing.
Defaults: `test-hit-ratio-min` 0.80 (judged over at least
`test-min-compile-requests`, default 20), and `min-free-disk-mib` 3072. A
breach prints a `::warning title=ci-telemetry-threshold::` annotation and is
named in the record's `threshold_breaches` (`none`, `test_hit_ratio`,
`min_free_disk`, or both comma-separated; null when thresholds did not apply).

On Windows and macOS (`sampler: unsupported-os`) every measurement is null. In
a container job (`container`) `/proc` shows the host, so CPU and memory are
null and only disk is reported. Telemetry never fails a job: without Python it
warns and exits 0, and a job that never ran start prints a record with
`sampler: not-started`. See the
[finish README](../.github/actions/ci-telemetry-finish/README.md) for every
field and the degraded states.

## Rust cache ownership

`setup-rust` and `generate-coverage` accept `cache-provider: github` or
`cache-provider: external`. Any other value fails before a cache step runs. The
default `github` mode preserves the actions' Cargo and uv GitHub caches;
setup-uv remains automatic, so its cache is enabled on GitHub-hosted runners
and disabled on self-hosted runners. Those Cargo caches archive the registry,
the Git index, and (for coverage) the installed Cargo binaries. The `target`
tree is deliberately uncached in both modes: sccache owns compiler output.

The uv cache still keeps reusable downloads, but these actions do not save
interpreter-bound script environments. A `uv run --script` environment is tied
to the exact Python interpreter that created it, so a restored environment from
a runner with a different patch version may not start. Cache-writing `setup-uv`
steps set `prune-cache: true`; actions that do not write caches disable that
save and still prune a caller-restored cache before their first uv command.
This may recreate a script environment on the runner; callers do not need to
change their workflow configuration.

Use `external` when the calling workflow mounts the same Cargo or uv paths
through another service such as a Namespace cache volume. The action then skips
its overlapping GitHub archive caches; it does not mount or report the external
cache itself. Mount the external cache before installing dependencies or
building, and report its own cache-hit signal in the caller.

The `use-sccache` input is independent. When the external service owns a local
sccache directory, set `use-sccache: 'false'`, install a trusted prebuilt
sccache binary, set `RUSTC_WRAPPER=sccache`, and mount that directory
explicitly. Otherwise the shared action would still select its GitHub-backed
compiler-cache integration even though its Cargo and uv archive caches were
disabled.

### Which sccache backend for which runner

On Ubicloud, use the proxy, which `setup-rust` selects by default. The proxy is
on the runner's own private network, so a hit costs almost nothing.

On a GitHub-hosted runner `setup-rust` uses local disk and caches it itself.
The GitHub Actions backend measured 0.28 s per cache hit against 0.42 s per
compile on Chutoro, which spends most of what it saves, and Whitaker's Windows
lane had every one of 643 writes rejected. The same lane against a local
directory under `actions/cache` recorded no read errors, no write errors and a
78 % warm hit rate, so that is what the action now does by default:

- sccache writes to `${{ runner.temp }}/sccache`;
- every run restores the newest directory the default branch saved for the
  same OS, architecture, compiler and job, preferring one saved for the same
  `Cargo.lock`;
- only a push to the default branch saves, so pull requests read and never
  write, and there is exactly one writer per lane;
- matrix entries that share a runner and compiler but build differently can
  keep separate lanes with `sccache-cache-discriminator`, which defaults to the
  job id.

A job whose default branch never pushes (for example, a workflow that runs only
on pull requests) stays cold; add a `push` trigger for the default branch to
the job that builds, so the trunk can save.

Hand-rolling this is no longer needed. Workflows that did the following can
drop it and leave `use-sccache: 'true'`:

- set `use-sccache: 'false'`, which turns off both the installation and the
  server, and install a pinned, checksum-verified sccache yourself;
- point `SCCACHE_DIR` at a directory inside the workspace and export
  `RUSTC_WRAPPER`;
- restore that directory on pull requests with
  `actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9`, the v6.1.0 pin;
- let one designated job save it on a push to `main`, so the readers and the
  writer do not contend for the key.

Keep that shape only where a lane needs an sccache the action does not install.
Its install is the lane's own, and pinned by version and digest, because
nothing here is built from source or fetched unverified. This one is for
**Linux x86_64 runners**, and only those: it names the
`x86_64-unknown-linux-musl` archive, and `sha256sum` is a GNU coreutils tool
that macOS does not ship. A macOS lane takes the `aarch64-apple-darwin` or
`x86_64-apple-darwin` archive and `shasum -a 256 -c`, and a Windows lane the
`x86_64-pc-windows-msvc` zip. Each has its own digest, published beside the
archive as a `.sha256` file.

```yaml
- name: Install sccache
  shell: bash
  env:
    SCCACHE_VERSION: v0.17.0
    SCCACHE_SHA256: >-
      67c4a96dd237c1f518f6b36083f270f9976d516f1e57fce891755ea782e50006
  run: |
    set -euo pipefail
    archive="sccache-${SCCACHE_VERSION}-x86_64-unknown-linux-musl.tar.gz"
    url="https://github.com/mozilla/sccache/releases/download"
    curl -fsSL -o "$archive" "${url}/${SCCACHE_VERSION}/${archive}"
    echo "${SCCACHE_SHA256}  ${archive}" | sha256sum -c -
    tar -xzf "$archive"
    install -Dm755 "${archive%.tar.gz}/sccache" "${HOME}/.local/bin/sccache"
    echo "${HOME}/.local/bin" >> "$GITHUB_PATH"
```

This pin is the lane's, and independent of the one `setup-rust` uses for
`mozilla-actions/sccache-action`. Across this estate the two do not currently
agree: Whitaker and Axinite pin 0.16.0, Chutoro and Wildside 0.17.0.

`rust-build-release` accepts both inputs too and forwards them to the
`setup-rust` step it runs internally, so a workflow that only calls the build
action can still name the cache owner, and inherits the sccache behaviour
described above along with it. It caches nothing itself, and rejects an
unrecognized `cache-provider` before installing a toolchain.

The coverage action's ratchet baseline is cached separately from all of this.
Its restore step uses `actions/cache/restore` and its save step uses
`actions/cache/save`, both at the same pinned revision, keyed by the run id.
Only the save step writes, so the two halves no longer contend for the key.
That pair reports its own bounded `hit`, `miss`, `skipped`, `disabled`, or
`error` restore state and `saved`, `skipped`, `disabled`, or `error` save
state, naming neither the key nor the baseline paths. Each outcome is also
written as a fixed `metric ratchet-cache.restore=<state>` or
`metric ratchet-cache.save=<state>` line, so a log scraper can read the result
without parsing the notice text. `disabled` means the ratchet is off; `skipped`
means an earlier failure stopped the step running.

### When the baseline is published

In the default `auto` mode the save publishes only on a `push` to
`refs/heads/main`. A `workflow_dispatch` never publishes, and neither does a
push to any other branch. `publish-baseline: always` lifts those two
restrictions, but never on `pull_request` or `pull_request_target`: a pull
request must not replace the baseline it is compared against, whatever the
calling workflow requests.

That matters for two reasons. A dispatch is how warm-cache evidence is
gathered, by re-running the same workflow over an unchanged tree; a run that
publishes disturbs the generation it was measuring, and adds an entry rather
than replacing one, since the key names the run. And a push to a branch other
than the trunk would advance the baseline that later pull requests are measured
against, which is a correctness question rather than housekeeping.

A repository whose merges fire no `push` event, because they land through an
automerge token, and one whose trunk is not called `main`, set
`publish-baseline: always`. The calling workflow is then responsible for
restricting the non-pull-request runs that should publish, since the action no
longer does. It defaults to `auto`, the guarded behaviour, so no caller
inherits the exception.

`ratchet-coverage` carries the same input and the same guard, including the
pull-request exclusion in `always` mode.

Runner providers can keep separate cache stores, and a save reaches only the
store of the runner it runs on. To fill a second one, `generate-coverage` takes
`baseline-artefact-name`, which hands the measured figures to a
`publish-coverage-baseline` job on the other runner. The hand-over needs
`with-ratchet: true` and a push to `refs/heads/main`, so a repository whose
trunk has another name, saving with `publish-baseline: always`, gets no
hand-over. See
[Splitting main coverage across runner providers](../.github/actions/generate-coverage/README.md#splitting-main-coverage-across-runner-providers).

## `ratchet-coverage` baseline caching

`ratchet-coverage` stores its coverage baseline in a GitHub cache between runs.
That cache used one constant key, `ratchet-baseline-<os>`. Cache entries are
immutable, so the key could only ever be written once and then held whatever
the first run after an eviction measured, which made later runs report a
decrease that had not happened.

The baseline is now keyed per run, `ratchet-baseline-<os>-<run id>`, restored
through the shared `ratchet-baseline-<os>-` prefix so each run recovers the
newest stored baseline. Nothing changes in how the action is called, and no
input moves. Existing entries under the old key are simply never read again;
the first run after this change starts from no baseline and stores one.

## Running coverage as the only test execution

`generate-coverage` accepts `all-features`, `all-targets`, and `doctests` so a
repository can make the coverage job its entire test run rather than executing
the suite twice. All three default to off, and the ratchet cache change above
is internal to the action, so a workflow already pinned to `v1` needs no edit
to keep its current behaviour. Opt in only when the coverage job must replace a
separate test job.

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    all-features: 'true'
    all-targets: 'true'
    doctests: 'true'
```

`all-features` supersedes `with-default-features` and is rejected alongside a
non-empty `features` list, because it already enables everything that list
could name. `all-targets` covers benches, examples, and every test target. Doc
tests are a separate Cargo target kind that `cargo llvm-cov`'s nextest path
cannot execute, so `doctests` runs them afterwards through
`cargo test --doc --workspace` with the same feature selection; that run is
uninstrumented and contributes no coverage. A `RUSTFLAGS` value the workflow
exports, such as `-D warnings`, applies to every Cargo invocation the action
makes.

## Coverage of a workspace with no tests

`generate-coverage` runs the Rust suite through cargo-nextest by default
(`use-cargo-nextest: 'true'`), and nextest exits with code 4 when it finds
nothing to run. A workspace whose crates have no tests therefore fails the
coverage step with `error: no tests to run`. Set `allow-no-tests` to let such a
workspace report zero coverage instead:

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: lcov.info
    format: lcov
    allow-no-tests: 'true'
```

The input defaults to `false`, so a repository that has tests keeps failing
when its test selection comes out empty. Turn it on only for a workspace that
genuinely has no tests: with it on, a test filter that accidentally selects
nothing passes silently as well. It passes `--no-tests=pass` to nextest, so it
has no effect with `use-cargo-nextest: 'false'`, where `cargo test` already
accepts an empty test set. When `with-cucumber-rs` is on, the cucumber.rs run
receives the same setting.

Both actions report bounded `hit`, `miss`, `disabled`, or `error` states for
their own archive caches in the workflow log and job summary. Coverage ratchet
baseline files remain separate GitHub caches when external mode does not mount
their paths.

## `msrv-check` action

A crate that declares `rust-version` promises its users a compiler floor.
`msrv-check` exercises it with one job, so the version is written once, in the
manifest, and never repeated in a workflow:

```yaml
msrv:
  runs-on: ubuntu-latest
  permissions:
    contents: read
  steps:
    - uses: actions/checkout@<sha>
      with:
        persist-credentials: false
    - uses: leynos/shared-actions/.github/actions/msrv-check@<sha>
```

The action reads `rust-version` from `Cargo.toml`, installs that toolchain with
`rustup`, and runs `cargo +<version> check --lib --locked --all-features`. That
is one compile of the library on the locked dependencies, not a second test
run, so it adds a small job beside the main one and no wall-clock time.

### Choosing what to check

- `manifest-path` names the manifest that declares `rust-version`, inside the
  checkout. A workspace member inherits the workspace value only when it writes
  `rust-version.workspace = true`, as Cargo does.
- `cargo-args` replaces the default `--lib --locked --all-features`. Quote a
  value that contains a space: `--features "a b" --locked`. For a workspace,
  name the package: `-p core --lib --locked`.
- The step's `msrv` output carries the version the check ran on.

### Why it drops the cargo config

A development repository's `.cargo/config.toml` usually suits its pinned
toolchain, not the MSRV: it may name nightly-only keys, such as a codegen
backend, that a stable Cargo rejects outright, or a linker such as mold that
the job does not install. By default the action removes `.cargo/config.toml`
(and the legacy `.cargo/config`) from the **runner's checkout**, from the
manifest's directory up to `GITHUB_WORKSPACE`, because Cargo reads every
parent's config, and it clears `RUSTFLAGS` and `CARGO_ENCODED_RUSTFLAGS`.
Nothing is committed. Set `keep-cargo-config: true` for a repository whose
config is valid on the MSRV. Each removed file is logged as a notice.

### Failures

A missing `rust-version`, an inherited value the workspace lacks, an unreadable
manifest, malformed `cargo-args` and a manifest outside the checkout fail the
job with a named error annotation before anything is installed. A failing
`rustup` or `cargo` fails the job with that command's exit status, annotated
with the phase that failed.

## `export-ubicloud-cache-credentials` action

Use this action on **Ubicloud runners only**, to make Ubicloud's cache proxy
reachable from shell steps.

A GitHub Actions runner exposes `ACTIONS_CACHE_URL` and `ACTIONS_RUNTIME_TOKEN`
to JavaScript action steps alone. Neither a workflow `run:` step nor a
composite action's `run:` step sees them, so a shell step that starts an
sccache server cannot learn where the cache lives. On Ubicloud those values
name a proxy on the runner's private network that stores objects in Ubicloud's
cache rather than GitHub's. The action reads them where they are visible and
republishes them through `GITHUB_ENV`.

It also exports `ACTIONS_CACHE_SERVICE_V2` empty. sccache's GitHub Actions
backend selects the v2 cache service whenever that variable is set, and the
proxy serves v1.

Run it before `setup-rust`, and leave `use-sccache: 'true'`. The two work
together now. `setup-rust` runs `mozilla-actions/sccache-action`, whose last
act is to write `ACTIONS_CACHE_SERVICE_V2=on` to `GITHUB_ENV`, together with
`ACTIONS_RESULTS_URL` and `ACTIONS_RUNTIME_TOKEN`. That undid the empty value
this action publishes, so every later step selected GitHub's v2 results service
and the first one to start a server bound it; Chutoro and Wildside both landed
zero objects in Ubicloud's store that way. `setup-rust` now records your value
before those steps and restores it after them, and starts the sccache server
itself once the restore is in effect. That was
[#441](https://github.com/leynos/shared-actions/issues/441).

The other two of those three exports are harmless here. On Ubicloud the runner
already gives JavaScript action steps the proxy's own `ACTIONS_CACHE_URL` and
`ACTIONS_RUNTIME_TOKEN`, which is how this action reads them, and
`ACTIONS_RESULTS_URL` is unset throughout. Only the v2 flag did damage.

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
- uses: leynos/shared-actions/.github/actions/export-ubicloud-cache-credentials@v1
- uses: leynos/shared-actions/.github/actions/setup-rust@v1
  with:
    use-sccache: 'true'
```

A lane that would rather own sccache outright can still set
`use-sccache: 'false'`, which turns off the installation as well as the server.
Nothing on the Ubicloud image provides the binary, and `RUSTC_WRAPPER=sccache`
naming a binary that is not on `PATH` fails every `cargo` invocation rather
than falling back to an uncached build, so such a lane installs a pinned,
checksum-verified release archive itself, exports the wrapper and the backend,
and starts the server in a step after those exports, because `GITHUB_ENV`
reaches only the next step.

Order matters either way, and for one reason: sccache reads its cache
configuration once when the server starts and keeps it for that server's life.
So the credentials must be published before anything starts a server, which
includes `setup-rust`.

The action fails the step when the cache URL or runtime token is absent, when
the URL does not parse, or when its host is neither `localhost` nor a
private-network address literal. `localhost` is the one name accepted; any
other host must be a complete IPv4 or IPv6 literal, so a DNS name that merely
begins with a private octet, or that would resolve to a private address, is
refused. A public host means the variable points at GitHub's own endpoint, so
this is not an Ubicloud runner and the action must not be used there. Both the
token and the URL are masked before anything is logged, because the URL's path
segment is bearer-like, and the single notice names the proxy's host and port
only. Each run reports one bounded
`metric ubicloud-cache-credentials.result=<state>` line, over `exported`,
`missing-cache-url`, `missing-runtime-token`, `invalid-url`, and `public-host`.

## `uv_gate`, the vendored uv helper

`uv_gate/uv_gate.py` is a standard-library script that a repository copies,
unedited, to `scripts/uv_gate.py` so that its gates run `uv` the same robust
way everywhere. It is a script, not an action, so a gate never fetches its own
runner over a network that may be failing. The
[`uv_gate` README](../uv_gate/README.md) has the full command and failure-class
tables, and the vendoring and digest steps.

Route the Makefile's `uv sync`, `uv run` and `uv tool run` calls through it.
The helper has no lock command, so lock updates (`uv lock`) stay separate:

```make
UV_GATE := python3 scripts/uv_gate.py

prepare:
	$(UV_GATE) prepare --group dev

test: prepare
	$(UV_GATE) run --group dev -- pytest -q

lint:
	$(UV_GATE) tool --from 'ruff==0.16.4' -- ruff check .
```

- `prepare` runs `uv sync --locked --offline`, and makes one online
  `uv sync --locked` only after a `cache-miss`, an `offline-resolution`, a
  `missing-python` or a `missing-git-source` failure.
- `run` runs `uv run --frozen --offline` and never goes online.
- `tool` runs a pinned tool with `uv tool run --offline`, warming it online
  once after one of the same four failures. The spec must be `name==VERSION`,
  `name@VERSION` or `git+URL@<full 40-character commit SHA>`, or
  `name[extra] @ git+URL@<full commit SHA>`.
- Set `UV_GATE_ALLOW_ONLINE=0` to forbid the online step entirely.
- The helper refuses (exit status 2) any `--refresh*`, `--upgrade*` or
  `--reinstall*` flag, `-U`, `-P`, `-n`, `--no-cache` and the flags it sets
  itself. It drops inherited `UV_OFFLINE`, `UV_NO_CACHE`, tokens and Git
  configuration, so a runner's environment cannot defeat the gate.
- It never logs a tool specification, only the package name, and ends each
  command with `uv-gate: metric uv-gate.<command>=<ok|failed|refused>`.

After editing the canonical file, every vendored copy must be refreshed to
match its digest; see the developers' guide.

## `install-tool` action

Installs one pinned, digest-verified tool from
[`.github/tool-manifest.toml`](../.github/tool-manifest.toml):

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
- uses: ./.github/actions/install-tool
  with:
    tool: cargo-nextest
    version: 0.9.143
```

From another repository, reference it by commit SHA rather than by a moving
tag, so the action code cannot change without the reference changing.

`version` is required and must name a manifest entry. There is no `latest`, and
a version the manifest does not carry fails closed rather than reaching for
whatever is newest. A newer version belongs in the manifest; making it float is
not the fix. An unpinned lookup is a network call in the critical path and a
dependency that changes underneath the lane, which is how a job on
[#440](https://github.com/leynos/shared-actions/pull/440) died with
`Unable to locate executable file: undefined`.

The manifest currently carries cargo-audit, cargo-nextest, cargo-llvm-cov,
cargo-dylint, dylint-link, sccache (0.12.0 and 0.17.0), merman-cli 0.7.0 and
act 0.2.89.

A consumer that owns its sccache cache, wrapper and server, and so opts out of
`setup-rust`'s managed sccache, can install just the executable with this
action and keep everything else as it is. Pin the full commit SHA, pass the
version, and read `outputs.path` (native) or `outputs.posix-path` (Bash). A
warm version probe does not authenticate restored bytes, so rotate the tools
cache key once on adoption and keep it to a trusted scope; the
[action's README](../.github/actions/install-tool/README.md) has the example
and the trust boundary.

### Verifying a tool whose version output carries words

The expected version string is `<binary> <version>` by default, so a manifest
entry named `brisk` at version `2.0.0` is verified against `brisk 2.0.0`. The
binary name leads because that is the shape most tools' `--version` output
takes. A few tools put different words there: act prints `act version 0.2.89`.
The optional `version-lead` key replaces the binary-name prefix, so act's entry
carries `version-lead = "act version"` and the expectation becomes
`act version 0.2.89`. A mismatch in the lead is a verification failure like any
other, so the check still fails closed on a tool that changes its wording. A
tool whose output shape is neither `<binary> <version>` nor a lead a manifest
records is a manifest defect rather than a substring that happens to be
accepted, because it would fail verification on a runner and nowhere earlier.

The archive extensions the manifest's `url` can carry are `.tar.gz`, `.tgz`,
`.tar.xz` and `.zip`. The extension picks the extractor: `.tar.xz` takes the
tarball extraction path, the same as `.tar.gz` and `.tgz`, rather than the zip
one, which only `.zip` takes. A target the manifest does not carry for the
requested tool fails closed rather than falling back to another target's
archive.

**Every pinned digest was computed here from an independent download of the
archive it describes. That is the trust anchor.** Where upstream publishes a
`.sha256` sidecar it was fetched and compared, and the entry records the result
in `sidecar-verified`, over `true`, `absent` when upstream publishes none, and
`false` when one exists and could not be read. The sidecar is a cross-check on
the pin's provenance and never the source of it: copying a digest out of one
records only that the sidecar agrees with itself.

Two limits are worth knowing before planning around it.

**Dylint publishes Linux archives only**, so `cargo-dylint` and `dylint-link`
fail closed on macOS and Windows, and a lane running Dylint there still has no
prebuilt option and builds from source. Asked for upstream in
[trailofbits/dylint#2068](https://github.com/trailofbits/dylint/issues/2068).
Every Tier 2b repository runs Dylint on `ubuntu-latest` today, so nothing is
blocked; this is here so that a lane moving off Linux discovers it now rather
than in a red gate.

**cargo-audit and cargo-llvm-cov publish no digest sidecars at all**, for any
target, so their entries carry `sidecar-verified = "absent"`. What is missing
is the corroboration of the pin, not any check CI performs, because the digest
is still verified on every download.

By default, the binary goes to `~/.cargo/bin`, and `bin-dir` moves it. Either
way the directory is added to `PATH`, so the next step calls the tool by name.
`bin-dir` must be absolute, since a relative one would make the `path` output
relative despite its name and resolve differently in a step with another
working directory. On Windows, `path` is the native form and `posix-path` the
one a `bash` step wants.

**The action archives nothing.** It installs, and a lane that wants an
installed tool to survive between jobs owns that cache step and its key,
exactly as it owns the sccache directory under the local-disk arm. What the
action does do is probe: a call that finds the exact version already present
skips the download and reports `cache-hit: true`. A binary of the right name
and the wrong version is a miss, because that is the failure worth catching.

Each run emits bounded `metric install-tool.*` lines covering resolution, the
cache probe, the download, the digest, the install and the version check. The
[action's README](../.github/actions/install-tool/README.md) lists the closed
set each ranges over.

## `install-whitaker` action

The `install-whitaker` composite action downloads a verified prebuilt
`whitaker-installer` from the requested Whitaker GitHub release and runs it to
install the Dylint suite. It never builds the installer from source. Use the
action from a workflow in this repository with its local path:

```yaml
- name: Check out the repository
  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

- name: Install Whitaker
  uses: ./.github/actions/install-whitaker
```

The repository must be checked out before invoking this local action.

**The action pins the installer and never the lints.** The installer is an
exact version, 0.2.11 by default, and the action refuses anything older than
0.2.9. The lint suite is a rolling release that every consumer takes from the
Whitaker default branch tip. A non-empty `suite-version` fails the step, and
`allow-suite-pin` no longer exists.

**Nothing is built from source.** Every run passes `--no-source-fallback` to
the installer, so a missing published lint library or Dylint tool archive fails
the run before Cargo starts. The action also reads the installer's output as a
backstop and fails a run that reports a source build. `ci-mode`, on by default,
checks the rolling assets before the installer runs and retries a short
absence. Set it off only where the rolling release cannot be reached; it no
longer permits a source build.

A run whose installer exits successfully records
`whitaker-installer.suite-source=<prebuilt|source>`. When that value is
`source`, the installer reported a source fallback, and the action records the
metric and then fails the run. An installer that exits with an error stops the
step before the metric is recorded. With `ci-mode` on, the asset check also
records the toolchain the published libraries were built with as
`whitaker-installer.suite-toolchain=<toolchain>`, so a lint result can be tied
to the compiler that produced it. With `ci-mode` off, that metric is absent.

The installer puts `cargo-dylint` and `dylint-link` in its tool directory:
`XDG_BIN_HOME` when it is set, otherwise `~/.local/bin`, and on Windows the
`.local\bin` directory under the user profile. The action adds that directory to
`PATH` for the installer, which checks the tools by running them, and appends
it to `GITHUB_PATH`, so later steps in the job can call `cargo dylint` and
`dylint-link` by name. The Windows images do not have the directory on `PATH`
by default.

**The Dylint driver builds from a verified snapshot.** From installer 0.2.11
the action also downloads the release's Clippy snapshot bundle, checks it
against a digest pinned in the action and against the release sidecar, and
hands it to the installer, so the driver build never clones public Clippy. Run
the lints through the installed `whitaker` wrapper: it sets the driver's
configuration for that run, and bare `cargo dylint` is unsupported. The
bootstrap directory is cached separately from the installer; a restored cache
is checked against the pins and wiped, with the reason logged, if it disagrees.
The action adds the installer's directory to `GITHUB_PATH` so the wrapper finds
it. The driver is rebuilt once on a new runner because Whitaker identifies a
ready driver by file identity, which a cache restore cannot keep. The
`clippy-snapshot-sha256` input supplies a digest for a bundle the action does
not pin, `bootstrap-cache-salt` isolates the cache for tests that pair runs,
and the `clippy-snapshot`, `driver-directory` and `bootstrap-cache-state`
outputs report the result. Installers before 0.2.11 have no bootstrap and run
as before.

The optional `installer-version` input selects the `whitaker-installer` version
and defaults to `0.2.11`; the action refuses any version before 0.2.9, because
older installers reject `--no-source-fallback`. Set the optional `cranelift`
input to `true` when the repository's builds select the Cranelift codegen
backend: the action then passes `--cranelift`, and the installer adds
`rustc-codegen-cranelift` to the lint suite's toolchain through rustup. The
optional `cargo-home` input defaults to `~/.cargo`; it controls the cached
`whitaker-installer` location
(`${{ steps.validate-inputs.outputs.installer-path }}`). The optional
`cache-provider` input defaults to `github`; use `external` when the caller
mounts this path and the installed suite through a Namespace cache volume.

In `github` mode, the action restores the installer and
`~/.local/share/whitaker` using a key containing the runner operating system,
architecture, installer version, `dylint.toml` hash, and effective expanded
Cargo home. A hit reuses both tool layers. On a miss, the action verifies the
release archive against a SHA-256 digest pinned in the action itself before
extracting its executable. A missing prebuilt asset is a hard failure.

The pinned digests live in `installer-digests.sha256` beside the action
manifest, so a compromised release cannot satisfy its own check by publishing a
matching `.sha256` sidecar. The sidecar is still fetched and must agree with
the verified archive.

Digests are computed in a way that does not depend on what the file is called.
`sha256sum` escapes its output line when the name it was given contains a
backslash or a newline, and a Windows runner's Git Bash paths contain
backslashes, so reading the digest back out of that line used to reject an
intact archive. The action now hashes the archive from standard input, where no
name appears, and strips a leading backslash from a digest read out of a
release sidecar. Windows lanes verify correctly with no caller change.

On Windows runners the staging directory comes from `RUNNER_TEMP`, which is a
native path, so under Git Bash it carries a drive letter. The action converts
it to POSIX form before use, because GNU tar reads a colon in an archive path
as remote `host:path` syntax and would try to resolve the drive letter as a
hostname. GNU tar is additionally told to treat a colon literally. Neither
affects a caller: no input changes, and Linux and macOS runners are untouched.

The pinned manifest takes precedence. Pass the optional `installer-sha256`
input only for an asset the manifest does not pin; a digest that disagrees with
a pinned one is rejected, and an asset with neither anchor fails before
anything is downloaded.

For an external cache, mount `~/.local/share`, not the terminal
`~/.local/share/whitaker` directory. The installer expects that child to be
absent for a fresh install; an empty volume mounted at the child looks like an
existing but invalid Git checkout.

## `install-mdtablefix` action

The `install-mdtablefix` composite action installs a pinned `mdtablefix` from
its prebuilt release through a hardened `cargo binstall`. It never builds the
tool from source. Every repository whose `make check-fmt` shells out to
`mdtablefix` should use it instead of its own installer step.

```yaml
- name: Check out the repository
  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

- name: Install mdtablefix
  uses: ./.github/actions/install-mdtablefix
  with:
    version: 0.6.1
```

The repository must be checked out before invoking this local action. The
optional `version` input names the exact release (0.5.1 or later; the default
is 0.6.1). The optional `binstall-version` input is deprecated and ignored: the
`cargo-binstall` installed when the runner has none is always the one pinned by
shared-actions' shared installer (v1.24.0). The optional `bin-dir` input
defaults to `~/.local/bin`; the executable lands there and the directory is
appended to `GITHUB_PATH`, so later steps call `mdtablefix` by name.

After an install the action compares the executable's SHA-256 with the digest
the release publishes beside the bare executable for the runner's platform
(`<asset>.sha256`, fetched over HTTPS), and reports
`install-mdtablefix.checksum=published`. A repository that wants protection
against a replaced release passes the optional `sha256` input, the digest of
the executable for the platform it runs on. The action then verifies against
that digest, downloads nothing, and reports
`install-mdtablefix.checksum=pinned`; a cached executable that does not match
the pin is replaced rather than run. A digest that differs, a download that
fails and a hashing error all end the run with
`install-mdtablefix.result=checksum-failed`, and the executable is removed.

### The two-step cache pattern

The action caches nothing itself, so one key keeps one owner. The workflow
restores `bin-dir` and then invokes the action. A directory that already holds
the pinned version short-circuits the install and reports
`install-mdtablefix.result=cached`.

```yaml
- name: Restore mdtablefix
  uses: actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0
  with:
    path: ${{ runner.temp }}/mdtablefix-bin
    key: mdtablefix-0.6.1-${{ runner.os }}-${{ runner.arch }}

- name: Install mdtablefix
  uses: ./.github/actions/install-mdtablefix
  with:
    version: 0.6.1
    bin-dir: ${{ runner.temp }}/mdtablefix-bin
```

Save that cache from one designated writer, on push to the default branch,
exactly as for every other tool cache in the estate.

### Platform support

`mdtablefix` 0.5.1 and later publish prebuilt archives for Linux and macOS on
`x86_64` and `aarch64`, and for Windows on `x86_64`. The action installs on all
five. Windows on `aarch64` has no asset, and neither does 32-bit Linux, so the
action fails closed there with `install-mdtablefix.result=no-prebuilt` rather
than compiling. A FreeBSD archive is published too, but GitHub offers no
FreeBSD runner label for the action to gate on, so it has no entry. Versions
before 0.5.1 are refused with `install-mdtablefix.result=invalid-input`: 0.5.0
published Linux archives only and carries `binstall` metadata that
cargo-binstall rejects (leynos/mdtablefix#458 and #459).

### Reported outcomes

Each run writes exactly one `install-mdtablefix.result` line to the job
summary, over `invalid-input`, `cached`, `installed`, `no-prebuilt`,
`binstall-unavailable`, `install-failed`, `checksum-failed` and
`version-mismatch`, plus at most one `install-mdtablefix.binstall` line over
`present` and `installed`, and at most one `install-mdtablefix.checksum` line
over `published` and `pinned`. A failure is also annotated with `::error`.

## `install-makeutil` action

The `install-makeutil` composite action installs makeutil's prebuilt static
Linux binary. It never builds from source and never calls `cargo`. Use it in
place of a `cargo install --git` step: the binary arrives in about a second
rather than after a from-source compile.

```yaml
- name: Check out the repository
  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

- name: Install makeutil
  uses: ./.github/actions/install-makeutil
  with:
    version: 0.1.2

- name: Parse a Makefile
  run: makeutil parse Makefile
```

The repository must be checked out before invoking this local action; use the
relative path without a version suffix. The `version` input names an exact
release of three numeric components and defaults to `0.1.2` when omitted; there
is no floating or `latest` value. `0.1.0` and `0.1.1` remain installable by
naming them. The optional `bin-dir` input defaults to `~/.local/bin`. The
executable lands there and the directory is appended to `GITHUB_PATH`, so later
steps call `makeutil` by name. The outputs are `path`, `version` and `result`.
`result` is set on every terminal path, a refusal or failure included, so a
workflow using `continue-on-error` can assert why the action failed; `path` and
`version` are set only on success.

### Supported runners and pinned versions

The action supports Linux `X64` and `ARM64` runners, installing the musl build
for each. Any other runner fails closed with
`install-makeutil.result=unsupported-platform` rather than compiling. A version
the action's digest table does not list fails with `unknown-version`; a new
makeutil release needs its digests added to the table before it can be
installed.

### Verification and HTTPS

The binary is downloaded over HTTPS only, and a redirect to any other scheme is
refused. Two digests must agree before anything is written to `bin-dir`: the
pinned table digest, and the digest in the release's own `.sha256` sidecar,
which must also name the expected file. A failed check leaves any binary
already in `bin-dir` untouched. The bytes are written to a staged file beside
the target and moved into place only once both checks pass.

### `install-makeutil` cache behaviour

Unlike `install-mdtablefix`, this action owns its cache. The key folds in the
version, the target and the pinned digest, which only the action knows. A
restored file is never trusted on arrival: it is re-verified against the pinned
digest and replaced when it does not match, so a stale or tampered entry
self-heals.

### `install-makeutil` reported outcomes

Each run writes one `install-makeutil.result` line to the job summary, over
`invalid-input`, `unsupported-platform`, `unknown-version`, `cached`,
`installed`, `digest-mismatch`, `sidecar-mismatch`, `download-failed` and
`install-failed`, beside one `install-makeutil.cache` line over `hit`, `miss`
and `stale`. `stale` means the cache restored an entry that was then rejected,
whether its replacement succeeded or failed, which distinguishes cache
degradation from an ordinary miss. A failure is also annotated with `::error`.

## `install-prover-tools` action

The `install-prover-tools` composite action installs Kani, Verus and Z3 through
`leynos/rust-prover-tools`, pinned by full commit SHA, and caches the
digest-checked archives. It installs only; the consumer's Makefile keeps the
targets that run proofs.

```yaml
- name: Install the prover tools
  uses: leynos/shared-actions/.github/actions/install-prover-tools@<sha>
  with:
    tools: kani verus
    runner-image: ubuntu2404
```

Without `prover-tools-sha` the action uses the estate revision, `74b3faf3…`.
Pass a full 40-character SHA to pin another; a tag or branch is refused. For
the default legacy Kani path, the one used when no `tools/kani/snapshot.toml`
pin applies, that revision installs the Kani 0.67.0 Linux x86_64 frontend from
`rust-prover-tools`' own immutable `kani-frontend-0.67.0-r1` release. That
frontend needs glibc 2.39 or newer: the installer refuses an older glibc, musl,
or an unidentified C library before it downloads anything, naming the required
and detected versions and `--compile`. Run this path on `ubuntu-24.04` or
`ubuntu-latest`. The floor does not apply to the snapshot path, to Verus or Z3
alone, or to a pin that selects a revision with other requirements. See the
README for the inputs, outputs and Kani snapshot support.

## `generate-coverage` action

The `generate-coverage` composite action runs `cargo llvm-cov` for Rust
projects and, by default, drives it through `cargo nextest`.

### Rust workspace arguments

Rust coverage includes the full workspace by default. The optional
`extra-cargo-args` input defaults to empty, so existing callers keep the same
`--workspace` command. Its value is split with Python's `shlex.split` rules;
quotes group text into one Cargo argument rather than invoking a shell. For
example, `--features "feature-a feature-b"` passes the feature list as one
argument. Unmatched quotes are rejected before Cargo starts.

The parsed arguments follow the manifest and feature-selection flags and come
before the report-format and output-path arguments. Supplying a package selector
(`-p`, `-p<crate>`, `--package`, or `--package=<crate>`) replaces the default
`--workspace`, so Cargo can limit coverage to the selected package. An
exclusion such as `--exclude <crate>` refines the workspace selection and keeps
`--workspace` in the command only when no package selector suppresses it; an
exclusion does not restore `--workspace`.

Do not include a bare `--` in `extra-cargo-args`; the action owns that argument
boundary and its report flags. Use `cucumber-rs-args` for cucumber test-runner
options.

The [migration guide](migrating-to-generate-coverage-extra-cargo-args.md)
carries tested adoption examples, the forwarding rules for `build-only` and
doctests, and a checklist.

When cucumber-rs coverage is requested with `with-cucumber-rs: true` and a
`cucumber-rs-features` path, the same parsed Cargo arguments reach both the
primary and cucumber-rs coverage commands. Use `cucumber-rs-args` for arguments
to the cucumber test command itself; those are parsed separately after Cargo's
`--` boundary.

With `build-only: true`, the package-selection tokens (`-p`, `--package`, or
`--package=<crate>`, plus `--exclude <crate>`) and feature flags (`--features`,
`-F`, `--all-features`, `--no-default-features`) are forwarded to the
instrumented build. `--exclude-from-test` becomes `--exclude`, and a package
selector replaces the default `--workspace`. The cache warm-up therefore
compiles the same selection as the later coverage run; other options, including
report-only ones, stay with `cargo llvm-cov`.

Doc tests run separately as `cargo test --doc` with the selected features and
the same package selection and feature flags: `--workspace` remains for an
exclusion, a package selector replaces it, and `--exclude-from-test` becomes
`--exclude`. Other options, including report-only ones, are not forwarded to
the doctest run.

### Rust tool installation

`cargo-llvm-cov` itself is installed from the repository's tool manifest
(`.github/tool-manifest.toml`), at 0.9.0. The installer selects the archive for
the runner's operating system and architecture (x86_64 and aarch64 Linux,
x86_64 and aarch64 macOS, x86_64 Windows), verifies its SHA-256 digest against
the manifest, extracts only the named executable into `CARGO_HOME/bin`, and
reuses an installed binary that already reports the pinned version. There is no
`cargo binstall` or `cargo install` fallback. 0.9.0 is the first release that
reads Cargo's new build-dir layout, which cargo 1.100 nightlies enable by
default; the previous 0.6.24 searched `target/llvm-cov-target/debug/deps` and
failed with `failed to collect object files` on those toolchains after every
test had passed. The same installer serves `ratchet-coverage`. The optional
`use-cargo-nextest` input defaults to `true`; set it to `false` to run
`cargo llvm-cov` directly instead of through `cargo nextest`.

When `use-cargo-nextest` is enabled, the action installs `cargo-nextest` by
downloading the pinned official release archive published by the
`nextest-rs/nextest` GitHub project. It never builds `cargo-nextest` from
source, and there is no `cargo install` fallback of any kind. The pinned
release is 0.9.145.

That pin fixes a warning flood under Cargo's new build-directory layout. Older
`cargo-nextest` releases replayed a build script's `cargo::rustc-env`
directives by opening `<out_dir>/../output` by hand, which depends on Cargo's
internal build-directory layout, so every workspace package with a build script
produced a repeated
`warning: could not find build script output file at …/build/<hash>/output`.
From 0.9.131 onward, `cargo-nextest` reads those directives from the structured
`build_script_info` that Cargo reports in its own JSON build messages instead,
and only falls back to the raw-file parse for a nextest archive written by an
older release. This action always runs a live `cargo llvm-cov nextest` build
rather than a pre-built nextest archive, so it never takes that fallback and
the warnings stop.

Before installation, the action verifies two separate SHA-256 digests: one for
the downloaded release archive, and a second for the executable that is
extracted from it. Both digests are pinned in the installer script alongside
the pinned `cargo-nextest` release version. Installation only proceeds once
both checks pass.

The action selects the release archive using the runner's operating system and
architecture:

- Linux x86_64, split into a `gnu` and a `musl` archive. The installer
  detects musl by probing the runner's libc through `ctypes.CDLL` and checking
  whether `gnu_get_libc_version` is present; its absence indicates musl.
- Linux aarch64, `gnu` only.
- macOS, a single universal archive covering both architectures.
- Windows x86_64 and Windows aarch64.

An unsupported platform, a failed download, or a digest mismatch -- for either
the archive or the extracted executable -- is a hard failure: the installer
exits non-zero and the action stops. There is no fallback to
`cargo install cargo-nextest` in any of these cases.

### Coverage artefact names and publication

The action reports the name it will publish the report under, as the
`artefact-name` output, and that name takes the shape
`<format>-<job>-<index>-<os>-<arch>`. The `artefact-name-suffix` input appends
one more segment after the platform components, so a caller can tell two
artefacts from the same job apart. An omitted or empty suffix adds no segment,
and both produce the same name. A suffix of only whitespace is *not* the same
case: it is a non-empty string, so it appends a segment, and because that
string normalizes away it takes the `extra` fallback —
`<format>-<job>-<index>-<os>-<arch>-extra`. Values with real content are
stripped of anything that is not alphanumeric, dash, or underscore and trimmed
of dashes, so `" Feature Nightly "` becomes `-feature-nightly`. A suffix
reaches the name composer as an explicit argument, alongside `output-path`,
rather than through an environment variable named after the input. `nektos/act`
exports composite inputs under their dashed names in addition to the
underscored ones the action sets itself, and a variable named after the input
would sit beside act's own copy of it, so one input would be read twice.
Passing both values as arguments is what lets the action run under act at all.

Publication is controlled by `publish-artefact`, which defaults to `"true"`.
Setting it to `"false"` suppresses only the upload: the report is still written
on the runner, and later steps in the same job can read it. The archive step
runs with `always()`, so a ratchet gate that trips a failing run still captures
the report rather than skipping it.

The action's own regression lane, `test-generate-coverage.yml`, runs the action
under `nektos/act` and sets `publish-artefact: ${{ !env.ACT }}`, so the report
is not uploaded while the run itself proceeds. A workflow cannot inspect act's
command-line flags to make that decision, so the gate reads `env.ACT`, which
act exports into every step; see the action's
[README](../../.github/actions/generate-coverage/README.md) for the naming and
publication details.

### Python coverage source scope

The action also accepts an optional `python-source` input, which defaults to
empty. An unset, empty, or whitespace-only value leaves Slipcover's automatic
source discovery in place, so existing callers are unaffected. A non-empty
value is passed through unchanged as a single `--source` argument, placed
immediately before Slipcover's `--branch` flag, so a comma-separated scope such
as `episodic,alembic` reaches Slipcover as one value rather than several paths.
Two scopes in use in the estate are `episodic,alembic` and `./lading`.

The scope is an inclusion boundary. By default Slipcover instruments files
under the working directory and skips the standard library and the running
interpreter's own `site-packages`. A second virtual environment inside the
repository, such as a project `.venv` that is not the one running the tests, is
under the working directory but is not the running interpreter's, so its
dependencies are instrumented, land in the report, and move the percentage for
reasons unrelated to the project. Naming the project's directories keeps that
foreign `site-packages` out of the number. Every entry must also be
repository-relative, as described next.

A non-empty value is validated before any coverage work begins, and the action
fails rather than measuring something other than what was asked for. An empty
entry such as `femtologging,,generated` is refused, and so is an entry with
surrounding whitespace, since `femtologging, generated` names a directory whose
name begins with a space, which Slipcover would never find: write the list
without spaces around the commas. Every entry must resolve inside the
repository: an absolute path, even one naming a directory inside the
repository, a path that escapes through `..`, and a symbolic link that resolves
outside the repository are each rejected, and the error names the offending
entries.

```yaml
- name: Generate coverage
  uses: ./.github/actions/generate-coverage
  with:
    language: python
    output-path: coverage.xml
    python-source: episodic,alembic
```

Slipcover 1.0.18's `pytest-xdist` plugin does not propagate `--omit` to worker
processes. If a project keeps tests alongside source files and relies on
`--omit` to exclude them, move the tests outside the source package or set
`pytest-workers: ""` to run tests serially. This limitation is documented for
Slipcover 1.0.18; confirm it applies before relying on it with a newer version.

The Python coverage environment is built on an interpreter the action resolves
explicitly: the optional `python-version` input, then `UV_PYTHON` when the job
sets it, then the first entry of `.python-version`, then the `python3` on
`PATH` that `actions/setup-python` installs. The run logs which rule chose it.
When none of these names an interpreter, or uv can neither find nor install the
one named, the step fails rather than measure on whichever Python uv would
discover. The interpreter's major.minor is part of the Python ratchet baseline
key, so moving to a new Python starts a fresh baseline instead of failing pull
requests against a figure measured on the old one; in a repository measuring
both Rust and Python, the Rust baseline restarts with it.

The resolver does not read `requires-python`. Whichever rule chooses the
interpreter, it must satisfy the project's `requires-python`, or `uv sync`
refuses it and the coverage step fails. Before `2a910bfc` the action ran a bare
`uv venv`, which picked a compatible interpreter by itself, so a lane whose
`actions/setup-python` step installs a version outside `requires-python` passed
on older revisions and fails from `2a910bfc` on. Set `python-version` in
`actions/setup-python` (or the action's own `python-version` input) to a
version the project accepts.

Separately, the action prepends the coverage environment's scripts directory --
the directory containing the `.venv-coverage` interpreter -- to `PATH` for the
coverage process, keeping the inherited `PATH` after it. An executable that a
test creates and then runs therefore resolves against the coverage environment
and can import the project development dependencies that `uv sync` installed
there.

## `linux-packages` action

`linux-packages` builds `.deb`, `.rpm` and other formats with nFPM. See the
[action README](../.github/actions/linux-packages/README.md) for the full input
table.

### Installing additional files

`additional-files` adds files such as generated shell completions to every
package. Supply one `source|destination` mapping per line. Sources may be
relative to `project-dir` or absolute; a symlink to a regular file is followed
and outside sources are allowed. Destinations must be absolute and must not
collide with, contain, or be contained by another packaged path. Each file
keeps its source permission bits, and nFPM globbing is disabled so paths are
treated literally. See the
[action README](../.github/actions/linux-packages/README.md) for a runnable
multiline example.

## `validate-linux-packages` action

`validate-linux-packages` installs a Debian or RPM package inside an isolated
root filesystem and checks its metadata, expected paths, and optional verify
command. See the
[action README](../.github/actions/validate-linux-packages/README.md) for the
full input table.

### Registry image refreshes

`refresh-base-images` defaults to `true`. For each format requested in
`formats` (the default is `deb` alone), the action runs `podman pull` for that
format's base image, named by `deb-base-image` or `rpm-base-image`, immediately
before Polythene exports it. A caller that accepts the default therefore
reaches the registry once per requested format on each run that reaches the
sandbox. On a persistent runner this refreshes a moved image tag instead of
silently reusing a stale local copy.

A run that skips the sandbox also skips the pull. The action skips sandbox
validation when the package architecture is one the detected host cannot run:
it is neither an alias of the host CPU nor an architecture-independent value
such as `all` or `noarch`. Such a run validates metadata only, so no image is
pulled and no refresh happens. If the host architecture cannot be detected, the
sandbox still runs.

Set `refresh-base-images: false` when the base image exists only in the local
Podman store, or to avoid the image pull itself. It does not make the run
offline: the action still runs `apt update` and installs `podman`, `bubblewrap`,
`proot`, and `mmdebstrap` on the runner before it validates. Override the
image and disable the pull together:

```yaml
- uses: leynos/shared-actions/.github/actions/validate-linux-packages@<sha>
  with:
    bin-name: rust-toy-app
    version: 1.2.3
    deb-base-image: localhost/debian:bookworm
    refresh-base-images: false
```

See
[Migrating to registry image refresh](./migrating-to-validate-linux-packages-image-refresh.md)
for the upgrade notes.

### `polythene` and `polythene-isolate`

The action runs the `polythene` executable it finds on `PATH`, unless
`polythene-path` names a script. It does not install `polythene-isolate`, so
the executable must already be present on the runner. `polythene-isolate` is
the distribution name used by this repository's local tooling and tests; the
Python import package and console script remain `polythene`.

## `macos-package` action

The `macos-package` action builds a macOS installer package from a compiled
binary and, optionally, a man page and licence. It must run on a macOS runner.

The binary, man page, and licence keep their existing `binary`, `manpage`, and
`license-file` inputs. Use `additional-files` to install further regular files
beneath `install-prefix`, such as generated shell completions. Each source must
be an existing regular file outside the action's `.macos-package` staging paths
(`pkgroot`, `build`, `Resources`, and `dist.xml`). Supply one mapping per line
in the form `source|relative/destination`, for example
`dist/completions/mytool.bash|share/bash-completion/completions/mytool` for a
Bash completion or `dist/completions/_mytool|share/zsh/site-functions/_mytool`
for Zsh.

A source with no destination, or an empty destination, is installed beneath the
prefix under the supplied filename. Destinations are relative to the prefix,
must name a file rather than a directory, and must not collide with the binary,
man page, licence, or another additional file. Collision checks follow the
payload volume's filename rules: a case-only alias is rejected on a
case-insensitive volume, and a canonically equivalent Unicode name is rejected
on a normalization-insensitive volume. Staging refuses to overwrite an existing
payload entry even when those checks do not recognize the alias. Source
permissions are preserved.

See the [action README](../.github/actions/macos-package/README.md) for the
full input and output tables.

## Test timeouts: four tiers, outermost last

Four independent timers can end a coverage run, and a caller sets them in four
different places. A run that dies without an obvious cause is nearly always one
of them.

| Tier                     | What it bounds                     | Where it is set                                        |
| ------------------------ | ---------------------------------- | ------------------------------------------------------ |
| Per-test `slow-timeout`  | one test                           | `.config/nextest.toml`                                 |
| nextest `global-timeout` | the whole test run                 | `.config/nextest.toml`                                 |
| Cargo watchdog           | one `cargo` invocation, wall clock | `cargo-wait-timeout`, or `RUN_RUST_CARGO_WAIT_TIMEOUT` |
| Job `timeout-minutes`    | the whole job                      | the job holding the coverage step                      |

The watchdog belongs to `generate-coverage` and defaults to 1,800 seconds.
Nothing in a caller's nextest configuration mentions it, which is how it comes
to sit underneath a larger nextest budget without anyone noticing.

`RUN_RUST_CARGO_WAIT_TIMEOUT` takes precedence over the `cargo-wait-timeout`
input, and the 1,800-second default applies only when neither is set. A blank
value counts as unset. The step prints the budget it chose before `cargo`
starts. It refuses a value that is not a number, is not finite, or is zero or
negative, before `cargo` starts. The error names the setting and quotes the
rejected value:

```text
::error::RUN_RUST_CARGO_WAIT_TIMEOUT must be a finite number of seconds greater than zero; got '0'
```

A value that is not a number at all now has its rejected value quoted too.
Nothing else about the check changed, so callers need to change nothing.

If a repository has set no value it is on 1,800 seconds and nothing in the
repository says so. That is not a budget anybody chose, and it is the state
that killed a dependency bump in `rstest-bdd` with 1,894 of its 1,897 tests
complete.

### Choosing a value

1. **Read several recent runs, not one, and not only the green ones.** Take
   the longest the coverage step has taken and note the run ids. One run is the
   coldest seen so far rather than a measurement of the cold case. Include runs
   a timeout ended: those are the strongest evidence an allowance was too
   small, and sizing from the successful ones alone reproduces the failure they
   recorded.
2. **Add what the watchdog covers and the inner timers do not.** Under nextest
   that is its `global-timeout`, plus a termination allowance, plus a cold
   build, plus the report phase that follows the test run. Without nextest, the
   observed step duration is the whole of it.
3. **Set it where the whole job can see it**, as
   `RUN_RUST_CARGO_WAIT_TIMEOUT` at job level or `cargo-wait-timeout` on the
   step, and record beside it what it was sized against.
4. **Check the job ceiling above it**, or the job is cancelled before the
   watchdog can report the overrun and the log that would have explained it is
   discarded.

### The arithmetic

The four clocks do not start together, so comparing the configured numbers is
not enough. The watchdog starts with `cargo` and covers the build; nextest's
global timeout starts only when tests begin; hitting that timeout starts a
termination procedure rather than stopping the run instantly; and the job timer
runs from job start through everything either side of coverage.

```text
termination allowance =  configured slow-timeout.grace-period
                         on Linux and macOS
                         0 on Windows

watchdog              >= global-timeout
                         + termination allowance
                         + termination safety margin
                         + cold-build allowance
                         + report-phase allowance

job ceiling           >  sum of every watchdog window in that job
                         + measured work outside those windows
                         + a stated margin above that sum
```

Six details of that arithmetic are easy to read past, and each has been got
wrong in this estate.

- **The job ceiling contains a sum, not a multiple.** Each invocation of the
  action gets its own watchdog, so a job running coverage twice for two feature
  sets can legitimately spend both, and the two need not agree.
- **The sum is of watchdog windows, not of coverage steps.** A single step can
  arm the watchdog more than once, because `doctests: 'true'` runs
  `cargo llvm-cov nextest` and then an uninstrumented
  `cargo test --doc --workspace`, and each is a separate `cargo` invocation
  with its own watchdog window. A doctest-enabled coverage step therefore has
  two watchdog windows, and a job running it must contain both. The doctest
  pass is one of two optional invocations rather than the only one:
  `with-cucumber-rs`, together with a non-empty `cucumber-rs-features`, runs
  the cucumber.rs scenarios under coverage in a follow-up invocation of its
  own. So a step asking for both arms *three* windows and one asking for
  neither arms one, and the count is one per `cargo` invocation the step causes
  rather than a fixed number.
- **The report-phase allowance is not the termination safety margin.** The
  report-phase allowance covers what `cargo llvm-cov` spends after nextest
  stops, merging profile data and writing the report out. It is reached after a
  *normal* test run. The termination safety margin covers nextest's own
  teardown and report writing after a *timeout cancellation*. A run can do one,
  the other, or both, so neither term subsumes the other and both belong in the
  sum.
- **The comparison is strict, by a margin stated in the workflow.** The
  ceiling must exceed the sum it contains, not merely reach it. A ceiling equal
  to that sum cancels the job at the moment the watchdog would have reported
  the overrun, which converts a legible failure into a cancellation with no
  log. This estate carries fifteen minutes.
- **The termination allowance is platform-dependent, and is two terms.**
  nextest's own grace-period default is ten seconds, but configurations
  generated from this estate's template carry five, so read the value. On
  Windows termination is immediate and the term is zero. Any floor added on top
  is a safety margin against a grace period nobody has read, not time nextest
  is known to need, so keep it separate.
- **The per-test budget is `period` multiplied by `terminate-after`.** A
  `{ period = "60s", terminate-after = 10 }` allows ten minutes, not one.
  Reading the period alone understated netsuke's largest allowance tenfold.

Measure the outside allowance per lane rather than once. A pull-request lane
and a trunk lane can differ by an order of magnitude in what they do around the
coverage step, so give each its own figure with its own run id, and hold a lane
nobody has measured to the largest until somebody does.

State both allowances and where they were measured. `generate-coverage`'s
README carries the rest: the exact text the watchdog prints, the precondition
that no `cargo` runs without a root manifest, and the shape of the contract
that asserts the ordering by value.

### What the report phase measures

The report phase is the gap between nextest's last test and its `Summary` line,
during which `cargo llvm-cov` merges the profile data it collected and writes
the report out. The `Summary` line is where the interval ends, not the
`Finished report saved to lcov.info` message printed after it: those two are
adjacent lines in the log, a millisecond or so apart, because nextest reports
the run and the message is printed almost immediately. The work being measured
happens before the summary, while nextest's own clock has already stopped, and
the summary's own figure is what dates the end of the test run. Measuring to
the later message would report about zero. Netsuke measured the interval by
reading it out of coverage-step logs, in three runs whose lanes carry
`doctests: 'true'`:

| Run         | Lane                | Report phase |
| ----------- | ------------------- | ------------ |
| 34914144521 | `ci.yml`            | 274 s        |
| 34897199699 | `ci.yml`            | 91 s         |
| 34920593593 | `coverage-main.yml` | 86 s         |

*Table: the report phase measured on three Netsuke runs. The worst is 274 s,
and an allowance is sized above it rather than at it, because each of those
runs measured a warm profile merge and none measured the cold case.*

### The Netsuke example

Netsuke's coverage lanes exercise every correction above at once, so they are
worth reading as a worked example. Both lanes pass `doctests: 'true'`, and
`[profile.ci]` sets `global-timeout = "13m"`, which is 780 s.

```text
watchdog requirement  =  780 s + 70 s + 600 s + 300 s
                      =  1,750 s

job ceiling           >  2 x 1,800 s + 900 s + 900 s
                      =  5,400 s, so above 90 minutes
```

The first sum is the five-term requirement: the whole-run budget, the
termination allowance (nextest's ten-second default grace period plus a 60 s
safety margin, since its configuration names no grace period), a 600 s
cold-build allowance, and a 300 s report-phase allowance. At 1,750 s it sits
below the 1,800 s watchdog the lanes carry. The second is the ceiling
requirement for a doctest-enabled coverage step: **two** 1,800 s watchdog
windows rather than one, 900 s of measured work outside them, and a 900 s
margin above that sum. That last line carries `>` rather than `=`, and the
difference is the point of the section: 5,400 s is the smallest sum a ceiling
must exceed, not a ceiling that satisfies it, so a job holding such a step
declares more than 90 minutes. Counting one window per coverage step gives
3,600 s and a ceiling equal to the sum, which is the inversion the strict
comparison rejects.

Both allowances are conservative, and neither is a value Netsuke declares. The
600 s cold-build allowance is for a compiler cache none of the sampled runs
had, so it is a figure the sizing chose rather than one a run measured; the
largest per-test allowance Netsuke actually declares is 420 s, and 600 s
appears only in synthetic fixtures. The 900 s outside allowance and the 900 s
margin are likewise sizing decisions, stated here rather than read from a
configuration file.

## Mutation testing and workspace shape

`cargo mutants` selects packages the way Cargo does. When started in a
workspace root that has a root package, it mutates that package and no other
member unless `--workspace` or another package selector is given. So a scoped
run over a member's files enumerates nothing while reporting success. A caller
in that shape passes `--workspace` through `extra-args`.

A virtual workspace, one with no root package, already mutates every member, so
the same flag changes nothing there. Check which shape a repository has before
applying the fix; adding the flag uniformly leads to concluding it did nothing.

A day whose only Rust changes are test files is a separate matter and needs no
caller change: `mutation-cargo.yml` drops the files cargo-mutants cannot act on
before scoping, and skips the job rather than running it to a failure.

A caller whose `.cargo/config.toml` selects the mold linker passes
`install-mold: 'true'` to `mutation-cargo.yml`, which forwards it to
`setup-rust`. See `docs/mutation-cargo-workflow.md`.

A caller whose `.cargo/config.toml` selects clang or lld passes
`install-clang-lld: 'true'` in the same way.

A mutation baseline that runs `mdtablefix` as a subprocess passes
`install-mdtablefix: 'true'`. The reusable workflow installs the pinned
prebuilt binary before `setup-commands`; its `mdtablefix-version` defaults to
`0.6.1`, and an optional `mdtablefix-sha256` replaces the release-published
checksum. The input defaults to off. See the
[mutation workflow guide](mutation-cargo-workflow.md#installing-mdtablefix).

The optional `rustflags` input controls flags for the mutation Cargo child.
Omitting it, or passing `rustflags: ''`, preserves inherited `RUSTFLAGS` and
`CARGO_ENCODED_RUSTFLAGS`. A nonempty value replaces `RUSTFLAGS` literally and
removes `CARGO_ENCODED_RUSTFLAGS` in that child; whitespace is a nonempty
value. For example, `rustflags: '-D warnings -C link-arg=-fuse-ld=mold'`
selects those flags without inheriting an encoded development-backend setting.
This does not install mold: use `install-mold: 'true'` when that linker is
required. CR, LF and NUL are rejected before tool lookup. See the
[mutation workflow inputs](mutation-cargo-workflow.md#inputs) for the full
contract. The direct Python runner API has a separate typed-argument migration
covered by
[the mutation Cargo Rustflags migration guide](migrating-to-mutation-cargo-rustflags.md).

A caller that vendors a Cargo build-graph dependency as a git submodule under
`third_party/` must pass `submodules: recursive` to `mutation-cargo.yml`;
`recursive` is required when that dependency contains nested submodules.
`'true'` checks out top-level submodules only, so it is not a substitute when
the path dependency is nested. The default `'false'` keeps the current
checkout, and the input is a no-op for a repository without a `.gitmodules`.

The caller job's own checkout does not populate the reusable workflow's jobs.
The workflow's `detect` checkout runs before `setup-commands` and cannot use
separate credentials, and this workflow documents no credential input for that
checkout. Submodules must therefore be public or accessible with the caller
repository's `github.token`; a private secondary repository should use a
workflow that can authenticate inside its mutation job. See the
[mutation workflow guide](mutation-cargo-workflow.md#inputs) and the
[v1.3.0 migration guide](v1-3-0-migration-guide.md#9-check-out-build-graph-submodules).

### Python mutation testing with mutmut

For the reusable Python workflow, mutmut's `source_paths`, `only_mutate`, and
`do_not_mutate` settings in `pyproject.toml` or `setup.cfg` decide which
changed source files are mutable; test-like names and directories alone do not
exclude a file, so use `do_not_mutate` for explicit exclusions. Scoped runs
require a non-empty `source_paths` setting and fail when the scope
configuration is missing or invalid; full `workflow_dispatch` runs do not load
changed-file scope. A changed-file window with no configured mutable source
skips `mutmut run` and adds a summary note “Skipped: changed files contain no
mutable source.” The workflow also removes its `INPUT_*` variables before
mutmut runs the caller's tests in-process for the baseline, so workflow inputs
cannot change the test environment. See the
[mutmut workflow guide](mutation-mutmut-workflow.md) for setup and inputs, and
the [migration guide](migrating-to-mutmut-scope-validation.md) when upgrading
an existing caller.

A caller whose `mutmut run` fails also receives a
`mutation-failure-diagnostics-mutmut` artefact holding `stdout.log`,
`stderr.log` and `metadata.json`. The capture covers `uv` startup and the
mutmut baseline, so a failure before the results listing or statistics file
exists still leaves evidence. Each stream keeps its first 512 KiB;
`metadata.json` records the bytes observed, retained and truncated together
with the command's exit status. The diagnostic upload is independent of the
`mutation-report-mutmut` results upload and treats missing evidence as a
failure. Because the mutmut step uses a step timeout, a graceful cancellation
still reaches verification and upload; a hard job cancellation can stop the job
before those steps run, and diagnostics are then best-effort. A run with no
relevant changes remains an intentional skip and produces no failure
diagnostics.

#### Installing prerequisites the mutation job needs

Two default-off inputs let the mutmut workflow's own `mutants` job install a
prerequisite that a caller job cannot supply: the workflow owns that job, so
another job cannot put a binary on its `PATH` or prepare its Python
environment. Both default to `false`.

- `install-makeutil: true` installs the pinned Makefile parser on the job's
  `PATH` after change detection and before the preflight. Set it when the
  baseline suite parses its Makefile.
- `prepare-environment: true` builds the caller's locked dependencies and the
  pinned mutmut into `$RUNNER_TEMP/mutation-libraries`, outside the checkout,
  and adds that directory to `PYTHONPATH`. Set it when the baseline spawns its
  own `uv` or `python`, which would otherwise not see the pinned mutmut.

See
[Installing a caller prerequisite the job owns](mutation-mutmut-workflow.md#installing-a-caller-prerequisite-the-job-owns)
for the full reference.

### Mutation environment preflight

Mutation testing copies the repository into a sandbox before it exercises a
mutant. A check can pass in the checkout and fail inside that copy, because the
copy carries only the files the mutation tool copies. The mutation environment
preflight runs before mutation testing and fails the job when the environment
the run will use cannot satisfy the repository's declared requirements. The
failure then names the missing prerequisite rather than appearing as a baseline
error inside `mutants/`.

The preflight is opt-in. `mutation-mutmut.yml` and `mutation-cargo.yml` both
expose a `preflight` boolean input, default `false`; when it is false no step
runs and the job is unchanged. Setting `preflight: true` on a mutation caller
opts in; the tested `opt-in` example in
[Mutation environment preflight](mutation-preflight.md#opting-in) shows the
caller snippet, and is exercised by the test suite.

In the mutmut workflow the preflight runs after change detection and before
mutmut, so an unchanged day costs nothing. In the cargo workflow it runs once
per shard, before cargo-mutants and after the installs and setup commands, so
it sees the tools that shard will see. That lane also takes a `project-python`
input, which the preflight uses to judge a declared `native.supported_python`
range against the interpreter the crate is built and tested with.

A repository declares its requirements once, in `[tool.mutation-preflight]` in
`pyproject.toml` or in `.github/mutation-preflight.toml`. Declaring both in one
checkout is refused, so exactly one source of truth binds the run. A repository
that declares nothing is not an error: the `manifest` phase reports `skipped`,
the interpreter is still checked, and the requirement phases report `skipped`.

Six phases run in order: `manifest`, `interpreter`, `native`, `sandbox`,
`commands` and `checks`. Each reports one of four statuses:

| Status    | Meaning                                                        |
| --------- | -------------------------------------------------------------- |
| `pass`    | The phase established what it checks.                          |
| `fail`    | The phase found something that must stop the run.              |
| `skipped` | The phase does not apply, or nothing was declared for it.      |
| `unknown` | The helper could not decide, and says so rather than guessing. |

*Table: the four preflight statuses. A run fails only on `fail`; `unknown` is
surfaced but does not block.*

A run that reaches report creation writes a phase/result envelope to
`mutation-preflight.json`, plus bounded per-check logs under `checks/`, in its
output directory. The workflows upload that directory under `always()`, so a
failed preflight still publishes its evidence:

- `mutation-preflight-diagnostics-mutmut` in the mutmut lane;
- `mutation-preflight-diagnostics-<slug>-<shard>` in the cargo lane.

The JSON report is the machine-readable verdict, and the same phases appear as
a table in the job summary. Diagnostics are available when the helper reaches
report creation; a failure before that, such as `uv` failing to start the
helper, leaves no report for the always-gated upload to publish.

For the declaration schema and the per-phase rules, see
[`docs/mutation-preflight.md`](mutation-preflight.md). To adopt the preflight
in an existing caller, see the
[v1.2.2 to v1.3.0 migration guide](v1-3-0-migration-guide.md).

## The problem

The nested `actions-rust-lang/setup-rust-toolchain` action exports
`RUSTFLAGS="-D warnings"` whenever `RUSTFLAGS` is unset. An ambient `RUSTFLAGS`
environment variable overrides Cargo's `build.rustflags` setting in
`.cargo/config.toml`. Together these two behaviours mean that a project whose
source tree needs specific compiler flags — the motivating case is a
`-Zpolonius=next` borrow-checker flag — silently loses them in every step after
toolchain setup, because the setup step's default (or an inherited value) takes
precedence over the project's own configuration.

Both actions expose a `rustflags` input so callers can control this behaviour
explicitly.

## `setup-rust`'s `rustflags` input

`setup-rust` forwards `rustflags` directly to the nested
`actions-rust-lang/setup-rust-toolchain` step, which exports it as `RUSTFLAGS`.

- The default is `-D warnings`, preserving the action's historical
  behaviour.
- Set it to extra flags to replace that default.
- Set it to the empty string to leave `RUSTFLAGS` unset, so an inherited
  value or the project's `build.rustflags` in `.cargo/config.toml` applies
  instead.

## `rust-build-release`'s `rustflags` input

`rust-build-release` pins its own nested `setup-rust` step. Its `rustflags`
input defaults to empty, meaning the environment is left untouched: the nested
`setup-rust` step still applies its own `-D warnings` default in that case.
Setting a value exports it as `RUSTFLAGS` in an "Export caller RUSTFLAGS" step
that runs *before* toolchain setup, so the nested `setup-rust-toolchain` step
defers to it and the build honours it.

## Precedence

`rust-build-release` never overwrites a `RUSTFLAGS` value the caller has
already exported: its export step checks whether the variable is set at all, so
an inherited value wins over the `rustflags` input even when that inherited
value is the empty string.

`setup-rust` has no such guard. It forwards `rustflags` to
`actions-rust-lang/setup-rust-toolchain` unconditionally, so what happens to an
inherited `RUSTFLAGS` is that action's decision, not this one's. Pass the empty
string to have it leave `RUSTFLAGS` alone.

## Usage examples

### `setup-rust`

Keep the default `-D warnings` behaviour (no input needed):

```yaml
- name: Check out the repository
  uses: actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0 # v7.0.0

- uses: ./.github/actions/setup-rust
  with:
    toolchain: stable
```

Pass an extra flag, replacing the default:

```yaml
- name: Check out the repository
  uses: actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0 # v7.0.0

- uses: ./.github/actions/setup-rust
  with:
    toolchain: nightly
    rustflags: "-D warnings -Zpolonius=next"
```

Defer to the project's `.cargo/config.toml`:

```yaml
- name: Check out the repository
  uses: actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0 # v7.0.0

- uses: ./.github/actions/setup-rust
  with:
    toolchain: stable
    rustflags: ""
```

### `rust-build-release`

Keep the default (environment untouched, `-D warnings` still applies via the
nested `setup-rust` step):

```yaml
- name: Check out the repository
  uses: actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0 # v7.0.0

- uses: ./.github/actions/rust-build-release
  with:
    target: x86_64-unknown-linux-gnu
    project-dir: rust-toy-app
    bin-name: rust-toy-app
```

Pass an extra flag required by the source tree:

```yaml
- name: Check out the repository
  uses: actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0 # v7.0.0

- uses: ./.github/actions/rust-build-release
  with:
    target: x86_64-unknown-linux-gnu
    project-dir: rust-toy-app
    bin-name: rust-toy-app
    rustflags: "-Zpolonius=next"
```

## Action selection

- Use `setup-rust`'s `rustflags` input when calling that action directly.
- Use `rust-build-release`'s `rustflags` input when using the build action,
  which pins its own nested `setup-rust` step and exports the value before that
  step runs.

## Install Nixie

The `install-nixie` action installs pinned Nixie and a version-checked Merman
command-line interface (CLI) binary for Mermaid validation. The runner must
provide `uv` and Cargo on `PATH`; Windows runners must also provide Git Bash's
`cygpath`. Before installation, the action runs `cargo binstall -V` as its
availability probe. Only if that command fails does it bootstrap
`cargo-binstall` 1.24.0 through the shared `install_binstall.sh` script (also
behind the `install-binstall` action), which verifies the upstream installer's
SHA-256 before running it. The later installation step checks for `uv` and
Cargo; if either is absent, the bootstrap may already have run, but the action
fails before installing Merman or Nixie.

To use the action from this repository, check out the repository before calling
the local action:

```yaml
- name: Check out the repository
  uses: actions/checkout@9c091bb21b7c1c1d1991bb908d89e4e9dddfe3e0 # v7.0.0

- name: Install Nixie
  uses: ./.github/actions/install-nixie
```

To use the published action:

```yaml
- name: Install Nixie
  uses: leynos/shared-actions/.github/actions/install-nixie@f6d2b0791f42678d5e7d0061e110dc1320f67566
```

The action accepts three optional version inputs:

| Input            | Default | Purpose                            |
| ---------------- | ------- | ---------------------------------- |
| `nixie-version`  | `1.1.0` | Nixie CLI release                  |
| `merman-version` | `0.8.0` | Merman CLI version to install      |
| `python-version` | `3.14`  | Python used by uv to install Nixie |

`nixie-version` must use three numeric components (`major.minor.patch`), while
`python-version` accepts two or three numeric components (`major.minor` or
`major.minor.patch`). Neither accepts leading zeroes except for a component
equal to zero.

Override the Nixie and Python pins when validating another supported toolchain
combination:

```yaml
- name: Install Nixie
  uses: leynos/shared-actions/.github/actions/install-nixie@f6d2b0791f42678d5e7d0061e110dc1320f67566
  with:
    nixie-version: "1.2.0"
    python-version: "3.13"
```

Any `merman-version` with the numeric `major.minor.patch` form is accepted. The
action requires three numeric components without leading zeroes. A malformed
version, an unsupported runner, or a version without a compatible prebuilt
binary fails with an error; source compilation is disabled. The action
recognizes `Linux/X64`, `Linux/ARM64`, `macOS/X64`, `macOS/ARM64`, and
`Windows/X64`, and asks `cargo-binstall` for the matching target triple. An
installation error, missing or unusable executable, or executable that reports
a different version also fails the step. The action stores Merman in
`${XDG_CACHE_HOME:-${HOME}/.cache}/merman/<version>/bin` (`.exe` on Windows)
and reuses that entry only when it runs and reports the exact requested
version; otherwise it removes the entry and reinstalls it. Callers that persist
tool caches must include `${XDG_CACHE_HOME:-${HOME}/.cache}/merman`.

The Linux Merman binaries link against the runner's glibc: 0.8.0 and 0.12.2
need glibc 2.38 (Ubuntu 24.04), while 0.7.0, 0.10.0 and 0.11.0 need glibc 2.35
(Ubuntu 22.04). The action does not gate on glibc. When the installed binary
fails its version probe on a runner below 2.38, the error names the runner's
glibc. Callers on Ubuntu 22.04 that rely on the default `merman-version`
(`0.8.0`) should move to an Ubuntu 24.04 runner or pin a release that needs
glibc 2.35, checking that the target asset exists first (`0.7.0` publishes no
Linux/ARM64 archive). The
[v1.2.2 to v1.3.0 migration guide](v1-3-0-migration-guide.md#8-install-nixie-the-default-merman-release-and-the-glibc-floor)
covers the default change in full.

`cargo-binstall` resolves the release through the GitHub API. The action passes
the job token to that one command, so cold installs get the repository's
authenticated rate limit instead of the address-shared anonymous one. Nothing
else started by the step inherits the token: the cached and freshly installed
Merman binaries and Nixie run without it. A job with no token falls back to
unauthenticated requests.

Merman's trust comes from crates.io metadata and checksums and from the binary
sources `cargo-binstall` selects; signatures are verified when the release
supplies them, and unsigned binaries are accepted. The action's own check is
that the installed command runs and reports the requested version, which does
not authenticate the binary's publisher or contents.

Nixie remains installed through ordinary `uv tool install` reconciliation and
forwards `python-version` to uv. The action requests `--force` only when the
expected executable shim is absent afterwards, and does not use
`nixie --version` as a probe. After both executable checks succeed, the action
appends the Merman and Nixie binary directories to `GITHUB_PATH`; a missing or
non-executable Nixie shim after repair causes the action to fail without
publishing either path. On Windows, the Merman path is written in Windows
format, while the uv tool directory is converted with `cygpath` to check and
repair the Nixie shim. Later workflow steps can therefore invoke `nixie` and
`merman-cli` directly.

## `report-scheduled-failure` action

Nobody is told when a scheduled workflow fails. This action raises an issue for
it. While that issue stays open, each later failure adds a comment. Once it is
closed, the next failure opens a new one. The action never closes an issue.

Add one job to the workflow that depends on the jobs to report on, with
`issues: write` on that job only. Give each workflow its own `lane`, a stable
key that ties its failures to its issue. Manual runs, pull requests and pushes
are never reported. A cancelled job counts only with `include-cancelled`, which
suits jobs that can reach their time limit, because GitHub cancels those.

Copy the caller from the
[action README](../.github/actions/report-scheduled-failure/README.md),
including its `if` condition. The condition keeps passing runs out of the
concurrency group, where one could displace the only report of a failure.

## Install YAML lint tools

The `install-yaml-lint` action installs the pinned YAML and workflow lint
tools: yamllint 1.38.0 through `uv`, and checksum-verified actionlint 1.7.12
and shellcheck 0.11.0 release archives. The three install together because
actionlint runs shellcheck on every `run:` script it finds on `PATH`. The
action has no inputs, so every consumer lints with the same versions. The
runner must provide `uv`, `curl`, `tar` and `install`, and either `sha256sum` or
`shasum`; only Linux and macOS on x86-64 and ARM64 are supported, and any
other platform fails closed.

```yaml
- name: Install YAML lint tools
  uses: leynos/shared-actions/.github/actions/install-yaml-lint@<40-hex-commit-sha>

- name: Lint
  run: make lint
```

Run the step before the step that runs `make lint`. The binaries are stored in
`${XDG_CACHE_HOME:-${HOME}/.cache}/yaml-lint/1.7.12-0.11.0/bin` and reused only
while they report the pinned versions. Reference the action by commit SHA so
Dependabot moves every consumer when the pins change.

## df12 Skylos and duplication gates

The `df12-skylos` and `df12-duplication` actions run the dead-code and
duplication gates from `df12-python-lints` in CI. Each provisions the package
at one commit through `uv tool run` (the `skylos` or `duplication` extra), runs
the installed command, and reports `exit-status` (`0` clean, `1` blocking, `2`
invalid or failed). `df12-duplication` first runs `install`, which downloads the
`nose` release named by `[tool.nose].version` and verifies its SHA-256 against
the digest table shipped in the package, so no digest lives in the action and
the binary is not cached between runs. The package commit is a literal inside
each action, so consumers move by bumping the SHA that references the action;
the repository keeps only its policy (`[tool.skylos]`, `[tool.df12_skylos]`,
`[tool.nose]`) and exceptions.

```yaml
- uses: leynos/shared-actions/.github/actions/df12-skylos@<40-hex-commit-sha>
- uses: leynos/shared-actions/.github/actions/df12-duplication@<40-hex-commit-sha>
```

When a repository also pins the package for local `make` runs, bump both pins
together. The per-action READMEs list inputs, outputs and result values.

## CodeScene coverage checks

`upload-codescene-coverage` installs its default CLI from the committed
manifest, rather than from a moving `latest` alias. The current Linux x64 pin
is cs-coverage 1.0.101 build `ca2b95180eff32b5072e81f20d718d7b747650be`; its
official archive is verified against SHA-256
`067503dc646c58c2d62c3315b55541e60e0b6343ef6d898650a9e0ae7cde0929` before the
action extracts it. The exact version, platform, and digest form the cache key
with no restore fallback. A requested version outside the manifest, an
unsupported runner, or a conflicting caller checksum stops before installation.
There is no source-build fallback.

The [`upload-codescene-coverage` action][codescene-coverage-action] supports
`upload` mode for analysed branches and `check` mode for the pull-request
changed-line coverage gate. `check` mode needs `CS_ACCESS_TOKEN` on the
pull-request lane, so a repository that follows main-owned coverage (below)
does not use it. In `check` mode, check out the full history (`fetch-depth: 0`)
and provide the CodeScene `project-url`; the CLI uses the merge base to
evaluate the gate. For LCOV, the report path must end in `.info`.

The pull request's base must already have coverage uploaded to CodeScene. If
that baseline is unavailable, `cs-coverage` cannot evaluate the gate; the
action preserves the CLI's normal diagnostics, adds the uploaded-base
explanation for status 2, and preserves the CLI's original exit status. It does
not use verbose diagnostics because they can expose Authorization headers.

In `upload` mode, two outcomes leave the job green without storing coverage.
Each adds an annotation and a line in the step summary:

- `CodeScene upload rejected`, a warning: CodeScene has no project for the
  repository that the token can reach. Create the project, then run the
  workflow again.
- `CodeScene upload skipped`, a notice: the report has no records, or no access
  token is configured.

Any other failure fails the job, including a report that cannot be read or
whose records do not match the repository.

Checks for stacked pull requests are intentionally skipped. When the pull
request base is not the repository's default branch, the action emits a warning
and skips the remaining check-mode steps, including CLI installation, artefact
upload, and the coverage gate. This lets a stacked pull request pass without
claiming that its changed-line coverage was evaluated; rebase or merge it onto
the default branch before relying on the gate result.

### Main-owned coverage

Main-owned coverage (concordat rule CV-005) keeps CodeScene and its credential
off every lane a pull request can start. This repository follows it, and it is
the shape the actions are written for.

- Pull-request lanes run `generate-coverage` with `with-ratchet: 'true'` and
  `publish-artefact: 'false'`. They compare against the ratchet baseline the
  latest `main` push saved, keep the report local to the job, and hold no
  `CS_ACCESS_TOKEN`. A lane that is also started by a push to `main` becomes a
  second writer of the baseline; give pull-request lanes no such trigger.
- One workflow that runs on pushes to `main`, and on no pull request,
  regenerates the same coverage, saves the next baseline, and runs
  `upload-codescene-coverage` in `upload` mode. Keep `CS_ACCESS_TOKEN` out of
  every `env`, since the action is composite and would pass a step's `env` on.
  Add a check step with an `id` whose sole command is
  `echo "available=${{ secrets.CS_ACCESS_TOKEN != '' }}" >> "$GITHUB_OUTPUT"`,
  guard the upload on that output being `'true'` and on
  `github.ref == 'refs/heads/main'` (a `workflow_dispatch` run selects its own
  ref), and pass `access-token: ${{ secrets.CS_ACCESS_TOKEN }}` directly. Key
  the workflow's `concurrency` group on the ref alone, such as
  `coverage-main-${{ github.ref }}`, with `cancel-in-progress: false`: a
  cancelled run loses its upload and its baseline write, and one group keeps
  uploads from pushes and dispatches in commit order. A manual re-run of an
  older run republishes that commit's coverage until the next push.
- `cv005-contracts check` (the shared contract library) judges a lane's
  `actions/upload-artifact` steps by what each `path` could select, but only
  where the lane's report can be: the lane job's own steps, the local actions
  that job runs directly or transitively, and later jobs that wait for it
  (`needs`, transitively) on a runner that may persist (`self-hosted`, a runner
  group or an unresolved expression), with their local actions. Uploads in
  unrelated jobs, in workflows with no coverage lane, or in actions no lane job
  runs are not judged. A path under `${{ runner.temp }}/` clears only when the
  rest is literal text with no `..` component and no further expression, since
  that directory lies outside the workspace. A lane job may also exclude other
  named events (`github.event_name != 'schedule'`) when its coverage step
  carries the pull-request guard. See
  [the scoped upload rule](./migrating-cv005-contracts-lane-upload-scope.md).
- Both sides pass the same `language`, the same `python-source` scope, and the
  same baseline file name, or the pull-request comparison reads a baseline
  measuring a different population, or one nothing writes.

A pull-request lane may still use `upload-codescene-coverage` in `install`
mode, which downloads the pinned CLI and contacts nothing. Anything that reads
the project configuration, `check` included, belongs in a workflow that runs
only from `main`. In this repository that is `test-codescene-parser-proof.yml`,
which is dispatch-only and bound to `refs/heads/main`; run it by hand after
changing the action, its manifest or the pinned CLI version.

To migrate a repository that ran `check` on pull requests, remove the `check`
step and its `fetch-depth: 0`, and add the pull-request ratchet inputs and the
publisher described above. The section "This repository's coverage publication"
in the [developers' guide](developers-guide.md) describes this repository's own
contract, which asserts every point in this list.

[codescene-coverage-action]: ../.github/actions/upload-codescene-coverage/README.md

## Dependabot auto-merge eligibility

The Dependabot auto-merge reusable workflow arms GitHub's auto-merge on a
dependency bump so it lands without a human review. Deciding that a pull
request qualifies therefore has to answer more than "did Dependabot open it?".

Every commit on the branch must be Dependabot's, wherever the commit list can
be read. Opening a pull request is not the same as writing what is in it, and
once Dependabot has opened one, anything pushed to that branch would otherwise
merge under the same rule, unreviewed. A branch carrying a commit Dependabot
did not write skips with `automerge_reason=foreign-commit:<sha>`, and the run
logs a notice naming each such commit and its author.

The qualification matters: where the commit list cannot be read at all the
check does not run, and the paragraph below says what happens then. What the
workflow guarantees is not that every merged branch was audited, but that no
branch merges over a foreign commit the audit saw.

Two consequences are worth knowing before pushing a fix onto a Dependabot
branch:

- **A co-authored commit counts as the co-author's.** A commit Dependabot
  pushed but a person co-wrote carries that person's change, so it makes the
  branch ineligible. The remedy is to open that change as its own pull request
  with its own review.
- **Dependabot stops rebasing an edited branch.** Keeping it current against
  the base branch becomes a manual job from then on. `@dependabot recreate`
  still works, but it rebuilds the branch from scratch and discards everything
  pushed onto it.

An auto-merge request already armed when the foreign commit arrives is
withdrawn rather than left in place, because GitHub keeps such a request alive
across a push and it would otherwise merge that commit as soon as the required
checks passed. Those runs report `automerge_status=cancelled`.

Arming and merging both name the head the audit read, so a push landing between
the two makes GitHub refuse the operation rather than act on a head nobody
looked at. That push starts its own run, which audits the new head.

Where the commit list cannot be read at all, the check fails open: the run
proceeds on the author alone and logs a warning saying so, because a query
fault that halted every consumer's auto-merge at once is a worse failure than
the one this prevents. A single commit whose credited authors came back
truncated, or which credits nobody at all, is treated the other way, as
foreign, since a partial or absent credit list certifies nothing.

Every run logs `automerge_commit_audit=` with one of `clean`, `foreign` or
`unreadable`, so the outcome can be counted without reading the notices.

See the
[Dependabot auto-merge reusable workflow](./dependabot-automerge-workflow.md)
for the merge-state rules, the required repository settings, and the full
decision log, and
[Migrating to the audited Dependabot auto-merge](./migrating-to-audited-dependabot-automerge.md)
before pulling in the next major tag.

## Delayed pull request comment

`.github/workflows/delayed-pr-comment.yml` waits a set number of minutes and
then posts one comment on a pull request, with `pull-requests: write` as its
only permission. Call it from a `workflow_dispatch` workflow in your
repository, pinned to a commit SHA of `leynos/shared-actions`.

| Input           | Rule                                     |
| --------------- | ---------------------------------------- |
| `pr_number`     | Whole number, 1 to 9999.                 |
| `delay_minutes` | Whole number, 0 to 345; read as base 10. |
| `message`       | The comment body, posted verbatim.       |

A value outside these rules fails the first step with an `::error::` naming the
allowed range, before anything sleeps or posts. The job's `timeout-minutes` is
355, so a delay within the cap leaves ten minutes of margin under GitHub's
360-minute limit. Inputs reach the shell only through `env:`, never through
`${{ }}` in a script, so a dispatcher cannot inject shell syntax.

See [Delayed pull request comment workflow](./delayed-pr-comment-workflow.md)
for the caller example, the limits and the reasoning.

## `fresh-consumer` and `fresh-consumer-admit`

`fresh-consumer` builds each published library the way a new resolver-2
workspace would, at the library's declared `rust-version`, from its packaged
archive. A library declares its feature selections and a canary program in
`[package.metadata.df12.consumer]`. `fresh-consumer-admit` refuses to publish
archives that the candidate report does not cover byte for byte. It is a second
check beside the locked minimum-version job, not a replacement for it.

See the [action guide](../.github/actions/fresh-consumer/README.md) for the
declaration, inputs, and usage. No repository makes the check required without
its owner's agreement, and none before 4 January 2027.
