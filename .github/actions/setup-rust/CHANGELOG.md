# Changelog

## Unreleased

- Retry a failed `cargo-binstall` install. The installer script's download, the
  installer itself, which downloads the binary, and the OpenBSD nightly check
  now each run up to three times through `.github/scripts/run_with_retries.sh`.
  Every checksum check is unchanged.

- Exclude unpacked crate sources from both GitHub cache paths and use a new
  key prefix to avoid restoring stale workspace sources during packaging.

- Run the shared `.github/scripts/install_binstall.sh` for the
  `Install cargo-binstall` step. The pinned version moves from v1.19.1 to
  v1.24.0 (the installer script's SHA-256 is identical at both tags) and now
  lives in the one script that `install-binstall`, `install-nixie` and
  `install-mdtablefix` also run.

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

- Add an opt-in `install-clang-lld` input. On a Linux runner it installs
  `clang` and `lld` via `apt`
  (`apt-get install --yes --no-install-recommends clang lld`), then verifies
  that `clang` and `ld.lld` land on `PATH`, failing the job with a clear
  `::error::` otherwise. Unlike `install-mold`, no version is pinned and no
  digest is checked, because `clang` and `lld` come from the runner's own
  Ubuntu archive rather than a cross-architecture download. On macOS and
  Windows it is a no-op with a notice. A new `clang-lld-status` output
  (`installed` or `skipped`) reports the outcome, and the step reports
  `metric setup-rust.clang-lld=<installed|skipped>`. The action sets no linker
  flag; the consumer selects clang/lld explicitly, for example through
  `CARGO_TARGET_<triple>_LINKER` and `RUSTFLAGS`. Lets consumers such as
  evert's coverage workflow drop their own apt step.

- Add an `export-rustc-wrapper` input (default `true`, no behaviour change) and
  a `sccache-path` output. `false` leaves `RUSTC_WRAPPER` unset for the job so
  a root lane run through `sudo -E` and nested cargo builds such as trybuild
  fixtures do not inherit a wrapper they cannot use; the server still starts,
  `SCCACHE_PATH` stays exported, and the caller scopes the wrapper to the
  commands that should use it. The export step reports a new `not-exported`
  outcome in `metric setup-rust.sccache.wrapper=<exported|not-exported|...>`.

- Raise sccache's server startup timeout to 60 s through an `SCCACHE_CONF`
  config file, merged into any config the caller already names, and make a
  server that will not start fail open. The 10 s default intermittently expired
  on Ubicloud while the server probed its cache backend, failing the job with
  "Timed out waiting for server startup". The step now warns, writes
  `RUSTC_WRAPPER=` to `GITHUB_ENV` and exits 0, still reporting
  `metric setup-rust.sccache.server=start-failed`. A fallback stays detectable:
  a `::warning title=sccache-fallback::` annotation (the title is a stable
  contract), the summary line
  `sccache: FALLBACK (cache disabled for this job)`, and a new `sccache-status`
  output (`started` or `fallback`).

- Add an opt-in `install-mold` input. On a Linux runner it installs the pinned
  mold release (2.41.0, or `mold-version`) for x86_64 or aarch64, verified
  against a SHA-256 table the action holds, and puts `mold` and `ld.mold` on
  `PATH` from the tool cache, keyed by version and digest. An unlisted version
  or architecture, a digest mismatch or a wrong version reported by the binary
  fails the job. On macOS and Windows it is a no-op with a notice. New outputs
  `mold-status` (`installed`, `cached` or `skipped`) and `mold-version` report
  the outcome, and bounded metrics report the cache state (`miss`, `hit` or
  `stale`), an elapsed-time bucket and, on failure, one category. A cached tree
  that has lost `ld.mold` or no longer runs is reinstalled. The action sets no
  linker flag; the consumer's `.cargo/config.toml` selects mold, with
  `rustflags: ''` so the default `-D warnings` is not exported as `RUSTFLAGS`
  over it.

- Select the sccache backend by runner. A JavaScript step reads
  `ACTIONS_CACHE_URL` and `ACTIONS_RUNTIME_TOKEN`, which `run:` steps cannot
  see. A private address literal is Ubicloud's proxy, whose credentials the
  action now masks and exports itself; any other runner with a runtime token
  gets local disk at `${{ runner.temp }}/sccache`, which the action restores on
  every run and saves only on a push to the default branch, keyed per lane (new
  input `sccache-cache-discriminator`, default the job id) and bounded to 2 GiB
  unless `SCCACHE_CACHE_SIZE` is set; nektos/act, or no token, gets local disk.
  A caller's `SCCACHE_GHA_ENABLED`, `SCCACHE_GHA_VERSION` or `SCCACHE_DIR`
  still wins. New input `expect-cache` (`ubicloud`, `github` or `any`, default
  `any`) fails a job when the selected backend differs, after caller settings
  apply, and new output `cache-backend` reports the selection. The metric
  `metric setup-rust.sccache.backend` now reports `ubicloud`, `github` or
  `local` in place of `gha`, `local` or `caller`. Fork-fallback jobs no longer
  need a handwritten guard around `export-ubicloud-cache-credentials` (#521,
  ADR 0005).

- Give the backend-selection step a `github-token` fallback, so nektos/act
  reaches it at all. `actions/github-script` validates that input as required
  before it runs any script, and its declared default, `${{ github.token }}`,
  is empty under act: the step died at input validation with "Input required
  and not supplied: github-token" before it could select local disk, the
  backend ADR 0005 promises under act. The fallback satisfies the validation
  without authenticating anything — the script never touches the client the
  action builds, and on a real runner the expression yields the runner's own
  token unchanged. A manifest test now holds it, since the Node harness stubs
  `@actions/core` and cannot see the validation.

- Pin `mozilla-actions/sccache-action` to sccache v0.17.0. Left unset, the
  action asks the GitHub API for the latest release on every job: a floating
  dependency and a network call in the critical path. That call timed out on PR
  #440 and failed the job with `Unable to locate executable file: undefined`, a
  red check with no step log behind it. A manifest test now holds that every
  invocation names a version. The x86_64 macOS invocation stays on v0.12.0, the
  last release to ship that target. Consumers pinning a prebuilt sccache of
  their own are unaffected and choose independently.

- Start the sccache server from a `run:` step of the action's own, last of the
  sccache steps, and restore the caller's `ACTIONS_CACHE_SERVICE_V2`,
  `ACTIONS_RESULTS_URL` and `ACTIONS_RUNTIME_TOKEN` after
  `mozilla-actions/sccache-action` overwrites them. That action's final act is
  to write `ACTIONS_CACHE_SERVICE_V2=on` to `GITHUB_ENV`, which is right on a
  GitHub-hosted runner and wrong on Ubicloud, where it overrode the empty value
  `export-ubicloud-cache-credentials` published and sent every cache write to a
  service the proxy does not serve. The caller's value is now read before those
  steps and written back after them. `use-sccache: 'true'` therefore works on
  Ubicloud, where callers previously had to set it to `false` and own sccache
  themselves. Each run reports
  `metric setup-rust.sccache.cache-service=<restored|unchanged|absent>`, the
  same over `results-url` and `runtime-token`, and
  `metric setup-rust.sccache.server=<started|started-stats-not-zeroed|start-failed|caller-set|missing-sccache-path>`.
  Only the v2 flag does harm today; the other two are restored because they
  belong to the sccache-action, and a version that started exporting a
  different results URL or token would break the proxy the same way. Zeroing
  the counters moves from the wrapper export to the server start, so
  `setup-rust.sccache.wrapper` no longer reports `exported-stats-not-zeroed`.

- Select the GitHub Actions cache backend. Without `SCCACHE_GHA_ENABLED`
  sccache writes to local disk, which nothing persists between jobs, so a
  consumer that set only `RUSTC_WRAPPER` paid for the wrapper and started every
  run with an empty cache. The variable is exported before the sccache-action
  steps, because sccache binds its backend once at server start, the
  `--zero-stats` in the wrapper step is what starts it, and `GITHUB_ENV`
  reaches only the next step. The selection order is: an explicit
  `SCCACHE_GHA_ENABLED` wins, `false` and empty included; failing that, a
  caller-set `SCCACHE_DIR` leaves sccache on their directory; otherwise the
  GitHub Actions backend is chosen. Each run reports
  `metric setup-rust.sccache.backend=<gha|local|caller>`.

- Export `RUSTC_WRAPPER` when `use-sccache` is enabled. `sccache-action`
  installs sccache and exports `SCCACHE_PATH`, but Cargo routes compilation
  through sccache only when `RUSTC_WRAPPER` names it, so consumers that did not
  set the wrapper themselves compiled without it while the action reported
  sccache as enabled. A caller's existing `RUSTC_WRAPPER` is left alone and
  reported in a notice. Statistics are zeroed after the export so a later
  `--show-stats` measures the caller's own build.

- Stop archiving the `target` tree. The Cargo cache now covers the registry and
  Git index only, its key is profile-agnostic, and sccache is the sole
  compiler-output cache.
- Add a `cache-provider` input. The default preserves the existing GitHub
  Cargo and uv archive caches; `external` disables them so callers can mount a
  single external cache owner without overlapping writes.
- Preserve setup-uv's automatic GitHub-hosted versus self-hosted default and
  report bounded Cargo and uv cache outcomes in the log and job summary.

## v1.0.16 - 2026-08-02

- Update actions/cache, sccache-action, and setup-msys2 to releases that use
  the GitHub Actions Node.js 24 runtime.

## v1.0.15 - 2026-07-29

- Add `rustflags` input forwarded to `actions-rust-lang/setup-rust-toolchain`.
  The default keeps the existing `-D warnings` behaviour; pass extra flags (for
  example `-D warnings -Zpolonius=next`) or the empty string to leave
  `RUSTFLAGS` unset, so the project's `build.rustflags` configuration applies.

## v1.0.14 - 2026-01-16

- Pin sccache to v0.12.0 on macOS x86_64 runners (x86_64-apple-darwin binaries
  were dropped in v0.13.0).

## v1.0.13 - 2025-07-26

- Add `workspaces` input and forward it to `Swatinem/rust-cache`.
- Validate workspace mappings so misconfigured caches fail fast.
- Leaving `workspaces` empty uses rust-cache’s default mapping `. -> target`.

## v1.0.12 - 2025-07-26

- Honour `.rust-toolchain.toml` when `toolchain` input is omitted, falling
  back to `stable` if no file exists.

## v1.0.11 - 2025-07-26

- Add `toolchain` input to select Rust toolchain.

## v1.0.10 - 2025-07-26

- Remove `sccache-action-version` input and pin the sccache step to
  commit `4097539ece2ebbb6fd759bb45e5f0321071ac87d` for reproducibility.

## v1.0.9 - 2025-07-26

- Install `uv` for running helper scripts.

## v1.0.8 - 2025-07-24

- Build OpenBSD standard library using the updated `library/std` path.
- New `openbsd-nightly` input allows specifying the pinned nightly toolchain.

## v1.0.7 - 2025-07-24

- Quote boolean defaults in `action.yml` to avoid type mismatches.

## v1.0.6 - 2025-07-24

- Cache OpenBSD standard library build and only rebuild on cache miss.
- Make macOS SDK version configurable via `darwin-sdk-version` input.
- Scope OpenBSD target installation to Linux runners.
- Fix README example indentation.

## v1.0.5 - 2025-07-24

- Install macOS cross build toolchain via `with-darwin`.
- Build OpenBSD standard library and add target via `with-openbsd`.
- Integrate `sccache` on non-release runs to speed up compilation.
- New `use-sccache` input controls this behaviour and caches `~/.cache/sccache`.

## v1.0.4 - 2025-06-21

- Optionally install SQLite development libraries on Windows via MSYS2 using the
  `install-sqlite-deps` input.

## v1.0.3 - 2025-06-20

- Install PostgreSQL client libraries on Windows via Chocolatey.

## v1.0.2 - 2025-06-20

- Document `BUILD_PROFILE` environment variable and fix README example

## v1.0.1 - 2025-06-20

- Document caching requirements, limitations and clarify when caches are saved.

## v1.0.0 - 2025-06-20

- Initial version.
