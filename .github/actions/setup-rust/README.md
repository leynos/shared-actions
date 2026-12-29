# Setup Rust

Install the Rust toolchain, cargo-binstall, and cache your build dependencies.
Optionally install PostgreSQL and SQLite system libraries for crates that
require them, and set up macOS or OpenBSD cross-compilers.

## Inputs

<!-- markdownlint-disable MD013 -->

| Name                        | Description                                                                                                                                                                                             | Required | Default                               |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | ------------------------------------- |
| toolchain                   | Rust toolchain to install (e.g., `stable`, `nightly`, `1.70.0`). If omitted, uses `.rust-toolchain.toml` when present, otherwise `stable`.                                                              | no       | _see description_                     |
| install-postgres-deps       | Install PostgreSQL system dependencies                                                                                                                                                                  | no       | `false`                               |
| workspaces                  | Cargo workspace to target mappings for `Swatinem/rust-cache`. Each non-empty line must use the format `workspace -> target`; leave empty to cache the default `. -> target`.                            | no       | _(empty)_ (defaults to `. -> target`) |
| install-sqlite-deps         | Install SQLite dev libraries (Windows)                                                                                                                                                                  | no       | `false`                               |
| use-sccache                 | Enable sccache for non-release runs                                                                                                                                                                     | no       | `true`                                |
| cache-provider              | Use the built-in `github` Cargo and uv caches, or `external` when the caller mounts one cache owner                                                                                                     | no       | `github`                              |
| save-cache                  | Whether this job writes the Cargo archive cache, or only reads it. Each resolved key has one owner, so set `false` in every job but that one.                                                           | no       | `true`                                |
| install-binstall            | Install cargo-binstall for faster binary crate installations                                                                                                                                            | no       | `true`                                |
| with-darwin                 | Install macOS cross build toolchain                                                                                                                                                                     | no       | `false`                               |
| darwin-sdk-version          | macOS SDK version for osxcross                                                                                                                                                                          | no       | `12.3`                                |
| with-openbsd                | Build OpenBSD std library for cross-compilation                                                                                                                                                         | no       | `false`                               |
| openbsd-nightly             | Pinned nightly Rust for OpenBSD                                                                                                                                                                         | no       | `nightly-2025-07-20`                  |
| rustflags                   | `RUSTFLAGS` exported by the toolchain setup step. Set to the empty string to leave `RUSTFLAGS` unset, so an inherited value or the project's `build.rustflags` applies.                                 | no       | `-D warnings`                         |
| sccache-cache-discriminator | Separates this job's sccache directory cache from other jobs on the same OS, architecture and compiler. Used only on a GitHub-hosted runner the action owns.                                            | no       | the job id                            |
| expect-cache                | The sccache backend the job requires: `ubicloud`, `github` or `any`. Anything but `any` fails the job when the selected backend differs, after caller settings apply.                                   | no       | `any`                                 |
| export-rustc-wrapper        | Export `RUSTC_WRAPPER` (naming sccache) to the rest of the job. `true` (the default) wraps every later cargo invocation; `false` leaves it to the caller, who scopes it from the `sccache-path` output. | no       | `true`                                |
| install-mold                | Install the pinned, digest-verified mold linker on Linux and put `mold` and `ld.mold` on `PATH`. A notice-only no-op on macOS and Windows. Sets no linker flag.                                         | no       | `false`                               |
| mold-version                | mold release to install. Only versions whose digests the action records are accepted.                                                                                                                   | no       | `2.41.0`                              |
| install-clang-lld           | Install `clang` and `lld` on Linux via `apt` and verify both land on `PATH`. A notice-only no-op on macOS and Windows. Sets no linker flag.                                                             | no       | `false`                               |

<!-- markdownlint-enable MD013 -->

## Outputs

<!-- markdownlint-disable MD013 -->

| Name             | Description                                                                                                                                                                                                              |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| sccache-path     | Absolute path of the installed sccache binary, for a caller scoping `RUSTC_WRAPPER` itself. Set once the server has started, so empty after a fallback, when sccache is not in use, or when the caller owns the wrapper. |
| cache-backend    | The sccache backend selected: `ubicloud`, `github` or `local`. Empty when sccache is not in use.                                                                                                                         |
| sccache-status   | `started` when the action started the sccache server, `fallback` when it would not start and the job compiles without the cache. Empty when the action did not start a server.                                           |
| mold-status      | `installed`, `cached` or `skipped` (off Linux). Empty when `install-mold` is not `true`.                                                                                                                                 |
| mold-version     | The mold version now on `PATH`. Empty when mold was skipped or not requested.                                                                                                                                            |
| clang-lld-status | `installed` or `skipped` (off Linux). Empty when `install-clang-lld` is not `true`.                                                                                                                                      |

<!-- markdownlint-enable MD013 -->

## Example

```yaml
- uses: ./.github/actions/setup-rust
  with:
    toolchain: 'nightly'
    install-postgres-deps: 'true'
    install-sqlite-deps: 'true'
    use-sccache: 'false'
    cache-provider: external
    with-darwin: true
    with-openbsd: true
```

The action installs `cargo-binstall` by default. Set
`install-binstall: 'false'` to skip this step. If you bump the pinned
`cargo-binstall` version, update both `BINSTALL_VERSION` and `BINSTALL_SHA256`
in `.github/scripts/install_binstall.sh` at the same time. Keep
`BINSTALL_VERSION` exported in that script: the downloaded installer runs in a
child shell and reads `BINSTALL_VERSION` from the environment. A plain shell
variable is not inherited, which makes the installer fall back to
`releases/latest`. You can obtain the new checksum by replacing `VERSION` with
the desired tag (for example, `v1.24.0`) and running:

```bash
VERSION="v1.24.0"
BASE_URL="https://raw.githubusercontent.com/cargo-bins/cargo-binstall"
curl -fsSL "${BASE_URL}/${VERSION}/install-from-binstall-release.sh" \
  | shasum -a 256 | awk '{print $1}'
```

When `install-postgres-deps` is enabled, the action installs PostgreSQL client
libraries via the package manager for the runner OS. On Linux, it uses `apt`
(`libpq-dev`). On Windows, Chocolatey installs `postgresql17` and exposes its
headers and import libraries through `PG_INCLUDE` and `PG_LIB` environment
variables.

When `install-sqlite-deps` is enabled, the action installs SQLite development
files using MSYS2 on Windows.

SQLite support on Windows is enabled by setting up an MSYS2 environment with
the MinGW toolchain and the `mingw-w64-x86_64-sqlite3` package, so the static
library and headers are available when compiling crates that depend on SQLite.

When `with-darwin` is enabled, the action installs the osxcross toolchain on
Linux so that Rust crates can be cross-compiled for macOS. The SDK version can
be configured via the `darwin-sdk-version` input and defaults to `12.3`. The
`x86_64-apple-darwin` and `aarch64-apple-darwin` Rust targets are installed so
that Cargo can produce macOS binaries.

When `install-mold` is `true` on a Linux runner, the action installs the pinned
mold release for the runner's architecture (x86_64 or aarch64). The archive is
checked against a SHA-256 the action records for that version and architecture,
and anything else fails the job: an unlisted version or architecture, a digest
mismatch, an archive without `ld.mold`, or a binary that reports a different
version. The verified tree is kept in the runner's tool cache under the version
and digest, so a second call in the same job, or on a runner whose tool cache
persists, reports `cached` and downloads nothing. On macOS and Windows the
input is a no-op with a notice, so a matrix can pass it unconditionally.

The action never selects mold for you. Choose it in the project's
`.cargo/config.toml`, which keeps local builds and CI on one configuration:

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

Set `rustflags: ''` as well. Cargo takes `RUSTFLAGS` in preference to every
`rustflags` entry in `.cargo/config.toml`, and the input's default,
`-D warnings`, is exported as `RUSTFLAGS`, so without it the configuration
above is ignored and the build links with the system linker while `mold-status`
still reports `installed`. For the same reason the job must not inherit a
`RUSTFLAGS` of its own. The configuration above carries `-D warnings` itself,
so nothing is lost.

When `install-clang-lld` is `true` on a Linux runner, the action installs
`clang` and `lld` via `apt` (`apt-get update`, then
`apt-get install --yes --no-install-recommends clang lld`) and then verifies
that `clang` and `ld.lld` are on `PATH`, failing the step with a clear
`::error::` if either is missing. Unlike `install-mold`, no version is pinned
and no digest is checked: `clang` and `lld` come from the runner's own Ubuntu
archive, the same source every other apt-installed dependency in this action
uses. On macOS and Windows the input is a no-op with a notice, so a matrix can
pass it unconditionally.

The action never selects clang or lld for you. Choose them explicitly, for
example to link an instrumented coverage build with `lld` for `llvm-tools`
/coverage compatibility:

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

When `with-openbsd` is enabled, the action installs the nightly toolchain
specified by the `openbsd-nightly` input (default `nightly-2025-07-20`), builds
the OpenBSD standard library from the Rust source tree, installs it into
`rustup`, and caches the result so that the `x86_64-unknown-openbsd` target is
readily available on later runs.

```yaml
      # Bring in MSYS2 plus the MinGW build of SQLite
      - name: Install MSYS2 toolchain and SQLite
        uses: msys2/setup-msys2@66cd2cce69caa17b53920067426061ca1de3a884 # v2.32.0
        with:
          msystem: MINGW64
          update: true
          install: >-
            mingw-w64-x86_64-toolchain
            mingw-w64-x86_64-sqlite3       # ships libsqlite3.a + headers

      # Build inside the MSYS2 shell so the linker sees /mingw64/lib
      - name: Build
        shell: msys2 {0}
        run: cargo build --workspace --all-targets --verbose
```

## Caching

With the default `cache-provider: github`, this action uses `actions/cache` for
the Cargo registry and Cargo Git dependencies only. The `target` directory is
deliberately uncached: sccache is the sole owner of compiler output. `setup-uv`
retains its historical automatic policy: its GitHub cache is enabled on
GitHub-hosted runners and disabled on self-hosted runners. These archive caches
are restored during setup, and the Cargo one is saved after the job unless the
caller says otherwise.

### One job owns the Cargo cache key

A GitHub cache key has one owner. When two jobs of a workflow write the same
key, one reserves it and the other is refused, and the entry can end up written
and then not readable. The Cargo key this action builds is
`<runner os>-cargo-<hash of rust-toolchain.toml and Cargo.lock>`, so every job
calling the action on the same runner operating system resolves the same key
and a workflow calling it twice there contends with itself.

The rule is one owner per resolved key, not one owner per workflow. Jobs on
different runner operating systems resolve different keys, so a Linux job and a
Windows job can each own theirs; two Linux jobs cannot.

`save-cache: 'false'` makes a call restore-only. It still reads the key, so the
registry is warm; it simply does not write. Set it in every job but the one
that owns the key that job resolves, and prefer as owner a job that runs on
every trigger the workflow serves, so the key is written whatever the event.

```yaml
  # The job that owns the key. Its default is to save, so this is explicit
  # rather than required.
  - name: Set up Rust
    uses: ./.github/actions/setup-rust
    with:
      save-cache: 'true'
```

```yaml
  # Every other job in the same workflow.
  - name: Set up Rust
    uses: ./.github/actions/setup-rust
    with:
      save-cache: 'false'
```

The default is `true`, so an existing caller keeps writing the key it wrote
before. A value other than `true` or `false` is refused rather than read as
"not false", because treating a typo as saving would quietly create the second
writer this input exists to prevent.

Set `cache-provider: external` when the caller mounts those paths through one
other cache service, such as a Namespace cache volume. External mode disables
both nested GitHub archive caches; it does not mount a replacement itself. The
caller must establish the external cache before installing dependencies or
building so each path has exactly one cache owner.

Example using an external cache owner:

```yaml
  - name: Set up Rust
    uses: ./.github/actions/setup-rust
    with:
      cache-provider: external
      use-sccache: 'false'

  - name: Mount the caller-owned cache
    uses: namespacelabs/nscloud-cache-action@c5f8dab7560444c4bf8dbc64f1b203431873c547
    with:
      cache: rust
```

When the workflow is not triggered by a `release` event and `use-sccache` is
enabled, the action also runs [sccache](https://github.com/mozilla/sccache) to
cache compiler output. The sccache action exports `SCCACHE_PATH`, naming the
binary it installed. It sets neither `RUSTC_WRAPPER` nor `SCCACHE_GHA_ENABLED`,
so this action sets both:

- `RUSTC_WRAPPER`, naming the installed binary, because Cargo routes
  compilation through sccache only when that variable is set. Without it
  sccache is installed and never used.
- a backend, because sccache otherwise writes to a local directory that
  nothing persists between jobs. It is chosen **before** the sccache steps,
  because sccache binds its backend once, at server start, and `GITHUB_ENV`
  reaches only the next step.

The backend is selected by runner, in a JavaScript step, because only an action
step can read `ACTIONS_CACHE_URL` and `ACTIONS_RUNTIME_TOKEN`
([ADR 0005](../../../docs/adrs/adr-0005-runner-aware-sccache-backend.md)):

- a private address literal in `ACTIONS_CACHE_URL` is Ubicloud's cache proxy.
  The action masks and exports both credentials, clears
  `ACTIONS_CACHE_SERVICE_V2` (the proxy serves v1), and selects `ubicloud`, so
  no `export-ubicloud-cache-credentials` step is needed first. Credentials that
  step already exported are recognized and not exported again;
- any other runner with a runtime token is GitHub-hosted and selects `local`
  disk at `${{ runner.temp }}/sccache`. The action caches that directory
  itself: every run restores the default branch's newest save for the lane (OS,
  architecture, compiler, `sccache-cache-discriminator` or the job id, then
  `Cargo.lock`), and only a push to the default branch saves. Under
  `cache-provider: external` it caches nothing;
- nektos/act, or no runtime token, selects `local` disk rather than failing.

An explicit `SCCACHE_GHA_ENABLED` or `SCCACHE_GHA_VERSION` still wins, `false`
and empty included, and is the way to get GitHub's cache service (`github`) on
a hosted runner; failing that, a caller-set `SCCACHE_DIR` leaves sccache on
their directory, uncached by the action. Set `expect-cache: ubicloud` on a job
that runs only on Ubicloud, so a missing proxy fails it instead of falling back
to local disk. Each run sets the `cache-backend` output and reports
`metric setup-rust.sccache.backend=<ubicloud|github|local>`.

A caller that has already set `RUSTC_WRAPPER` keeps its value, and the action
says so in a notice.

### Declining the job-wide wrapper

The wrapper is exported through `GITHUB_ENV`, so every later step inherits it,
including processes that cannot use it. Two cases have been seen. A root lane
run as `sudo -E make test` carries it into root's cargo, whose `rustc` then
talks to an sccache server that belongs to the runner user and fails with
"Permission denied" writing into the target directory root created. Nested
cargo builds, such as trybuild fixtures that compile a crate afresh, inherit it
too and have been seen to run several times slower under it.

Set `export-rustc-wrapper: 'false'` to leave `RUSTC_WRAPPER` unset for the job.
The server still starts and `SCCACHE_PATH` stays exported, and the
`sccache-path` output names the binary, so a job wraps only the commands that
should use it:

```yaml
- uses: leynos/shared-actions/.github/actions/setup-rust@<sha>
  id: setup-rust
  with:
    export-rustc-wrapper: 'false'
- run: RUSTC_WRAPPER="${{ steps.setup-rust.outputs.sccache-path }}" cargo build
```

A job that keeps the default can decline for one step instead. For a nested
build, set `RUSTC_WRAPPER: ''` in the step's `env:` (an empty value counts as
unset for Cargo). For a root lane, put `RUSTC_WRAPPER=` inside the `sudo`
command, after `-E`: `sudo -E env RUSTC_WRAPPER= make test`.

A step that reads sccache's statistics after the build should use
[`sccache-report`](../sccache-report) rather than call `sccache --show-stats`
itself: a server that fell back never started, and asking it for statistics
returns empty defaults, a table of zeros that reads as a broken integration.
(`sccache --zero-stats`, by contrast, starts a server when none is running.)

### Who starts the server, and when

The action starts the sccache server itself, in a `run:` step that is the last
of its sccache steps. That position is the whole of the design: sccache reads
its cache configuration once, when the server starts, and never rebinds it, so
the server has to start after every export that could change the answer. Before
this step existed the server started as a side effect of the first client
command, and no step in the log named the moment the cache was bound.

Because the server is fresh, its counters begin at zero, and a caller's later
`sccache --show-stats` measures their own build. The step only restarts a
server the action's own wrapper export owns, which it learns from that step's
output rather than from the environment: an inherited `RUSTC_WRAPPER` may name
this very binary, when a caller ran `setup-rust` earlier in the job or nested
it through `rust-build-release`, and stopping that server would discard the
statistics of everything compiled so far. Each run reports
`metric setup-rust.sccache.server=<started|start-failed|caller-set|missing-sccache-path>`.
The server gets a 60 s startup timeout through an `SCCACHE_CONF` file the step
writes (a config you already name is kept, and a timeout you set wins). If it
still will not start, the step clears `RUSTC_WRAPPER` and lets the job compile
without the cache instead of failing, and says so three ways: a warning
annotation titled `sccache-fallback`, the line
`sccache: FALLBACK (cache disabled for this job)` in the job summary, and
`sccache-status=fallback` as an output (`started` otherwise). The annotation
title is a contract that estate-wide detectors match on; it never changes.

Some exports have to be put back rather than made. The last thing
`mozilla-actions/sccache-action` does is write `ACTIONS_CACHE_SERVICE_V2=on` to
`GITHUB_ENV`, along with the runner's own `ACTIONS_RESULTS_URL` and
`ACTIONS_RUNTIME_TOKEN`. On a GitHub-hosted runner that is what a caller wants.
On Ubicloud the v2 flag overrides the empty value
`export-ubicloud-cache-credentials` published, and the proxy serves v1, so
every write goes to a service that is not the one holding the cache.

The action therefore reads all three before those steps and writes back any
that changed, reporting
`metric setup-rust.sccache.cache-service=<restored|unchanged|absent>` and the
same over `results-url` and `runtime-token`. Only the v2 flag does harm today;
the other two are recorded because they belong to the sccache-action, and a
version that started exporting a different results URL or token would break the
proxy the same way and just as quietly. The token is masked before it is
recorded, and the notices name variables rather than values.

**A caller who never set a variable keeps the action's value**, including the
`on` that suits GitHub's service. Restoring an absence would clear it and point
sccache at a v1 service GitHub no longer runs. On Ubicloud the selection step
sets the flag empty itself (so does
[`export-ubicloud-cache-credentials`](../export-ubicloud-cache-credentials), if
a job still runs it first), and this restore is what carries that choice past
the sccache steps. It is what makes `use-sccache: 'true'` reach the proxy at
all.

Where the compiled objects go follows from the backend. On Ubicloud's proxy, or
on GitHub's service where a caller enables it, the `ghac` arm, sccache stores
them through the cache service; there is no local directory and no cache key of
this action's own. On a GitHub-hosted runner left to the action, they go to
`${{ runner.temp }}/sccache`, which the action bounds to 2 GiB (unless
`SCCACHE_CACHE_SIZE` is set), restores on every run and saves on a push to the
default branch, under a key separate from the Rust dependency cache above. A
caller-selected local backend is the alternative: an explicit
`SCCACHE_GHA_ENABLED` that is not true-like, which includes `false` and an
empty value, or a caller-set `SCCACHE_DIR`. Objects then go to that directory,
defaulting to `~/.cache/sccache`, and the action archives none of it; a lane
that wants it to survive between jobs owns the cache step and its key.

On Ubicloud, `setup-rust` publishes the proxy credentials itself, so
`use-sccache: 'true'` is the right setting there with no other step. The
[`export-ubicloud-cache-credentials`](../export-ubicloud-cache-credentials)
action stays available for jobs that need the credentials for something else;
if a job runs it, it must run **before** `setup-rust`, and its exports are
recognized rather than repeated.

On a GitHub-hosted runner the action uses local disk by default, for the
measured reason: the GitHub Actions backend managed 0.28 s per cache hit
against 0.42 s per compile on Chutoro, which is most of the benefit gone, and
Whitaker's Windows lane had every one of 643 writes rejected. The same lane on
a local directory under `actions/cache` had no read errors, no write errors and
a 78 % warm hit rate. Owning that cache yourself remains an alternative, for a
lane that needs an sccache this action does not install: set
`use-sccache: 'false'`, install a pinned sccache, **export `RUSTC_WRAPPER`
naming it**, point `SCCACHE_DIR` at a directory inside the workspace, restore
it with `actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9` on pull
requests, and let one designated job save it on a push to `main`. The wrapper
is the step that is easy to leave out and impossible to notice:
`use-sccache: 'false'` turns off this action's export along with its
installation, so without it Cargo never routes through the sccache the lane
just installed and cached. That is the failure #437 was. Ubicloud is the
opposite case: its proxy is on the runner's own network, so the `ghac` arm is
the fast one there.

The revised Node.js-backed actions are pinned to specific commits for
reproducibility: `actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9`,
`mozilla-actions/sccache-action@fc920bf0ec8de6ee65d409111f7ec508035751ba` and
`msys2/setup-msys2@66cd2cce69caa17b53920067426061ca1de3a884`.

### Sizing `SCCACHE_CACHE_SIZE`

Repositories across this estate build in two shapes: a debug or dev-fast tree
built with Cranelift and linked with mold for lint and test, and an instrumented
`target/llvm-cov-target` tree built with the LLVM backend for coverage. Both
shapes coexist in one sccache store because sccache keys entries by compiler
flags, so objects from the two shapes never collide. Measured runs confirm
this: Whitaker run 33744418209 (coverage under `-C instrument-coverage`) and
Cuprum run 33677926269 (Cranelift-built Whitaker lints) each report
`Non-cacheable compilations 0`.

sccache defaults to a 10 GiB store. On the `ghac` arm
(`SCCACHE_GHA_ENABLED=true`) the service's own limit applies instead. On the
hosted local arm the action owns, it exports `SCCACHE_CACHE_SIZE=2G` unless the
caller set one, because every trunk push saves a new entry against the
repository's cache quota; no sizing input is exposed beyond the variable
itself. Callers who self-manage a local sccache directory should raise
`SCCACHE_CACHE_SIZE` above the default so one store holds both build shapes
rather than evicting one to make room for the other.

An external cache does not replace this compiler-cache backend automatically.
Callers that use a local cache volume for sccache must pass
`use-sccache: 'false'`, install a trusted prebuilt sccache binary into a cached
path, set `RUSTC_WRAPPER=sccache`, and mount its cache directory themselves.

The archive notice and summary identify the runner OS (Linux, macOS, Windows)
and provider (github, external). Unrecognized values become `unknown`, even
when validation fails. The Cargo and uv fields report `hit`, `miss`, `disabled`
or `error`. A successful Cargo restore leaves its output empty on a miss. An
absent uv observation is `unavailable`. These fields never include cache keys,
paths, credentials or command output.

The `setup-rust.sccache.server` metric distinguishes `started`,
`started-stats-not-zeroed` and `start-failed` when starting the server. After
compilation, use `sccache-report` for statistics and `ci-telemetry-finish` for
separate read and write error counts. External cache hit telemetry remains the
caller's responsibility because this action does not mount that cache.

### Extent and limitations

- GitHub limits the total cache size to 5 GB per repository and OS, so old
  entries may be evicted.
- Caches are scoped to the runner OS; Linux, macOS, and Windows caches are
  independent.
- The cache is best-effort: if the key changes or the cache is evicted, the
  build will proceed without cached artefacts.

### Effective use

- Keep `rust-toolchain.toml` and `Cargo.lock` files checked in to ensure stable
  cache keys.

Release history is available in [CHANGELOG](CHANGELOG.md).
