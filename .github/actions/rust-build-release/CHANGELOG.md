# Changelog

All notable changes to this project will be documented in this file.

The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- Avoid unkeyed uv caches in Rust-only consumer jobs.

### Added

- Add `cache-provider` and `use-sccache` inputs, forwarded verbatim to the
  nested `setup-rust` step. The defaults (`github` and `true`) preserve the
  existing caching behaviour; `cache-provider: external` lets a caller that
  already owns the Cargo and uv paths, such as an Ubicloud or Namespace lane,
  avoid a second cache owner. An unrecognized `cache-provider` fails before
  toolchain setup.

- Add a `rustflags` input exported before the toolchain setup step so
  builds that require specific flags (for example `-Zpolonius=next`) are not
  stripped by the nested setup step's `-D warnings` default, which shadows the
  project's `build.rustflags` configuration. A pre-existing `RUSTFLAGS`
  environment variable still takes precedence.

- Cross-compile and stage `x86_64-unknown-illumos` artefacts from Linux runners.
- Provide shared packaging fixtures and helpers that build the sample project
  once and produce `.deb` and `.rpm` artefacts for the integration tests.
- Support staging and packaging for `unknown-linux-musl` targets alongside GNU
  triples for x86_64, aarch64, i686, arm*, and riscv64 builds.
- Require containerized `cross` builds for FreeBSD targets on non-FreeBSD hosts
  to enable `x86_64-unknown-freebsd` cross-compilation.
- Automatically export `CROSS_CONTAINER_ENGINE` for the detected container
  runtime when running FreeBSD builds with `cross`.
- Add a `manifest-path` input for selecting an alternate Cargo manifest.
- Add a `toolchain` input for explicitly overriding the resolved build
  toolchain.

### Changed

- Move the nested `setup-rust` pin to a revision that retries failed
  `cargo-binstall` downloads. Its inputs, defaults and outputs are unchanged.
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

- Inherit the nested `setup-rust` step's sccache server start and its restore
  of a caller's `ACTIONS_CACHE_SERVICE_V2`. `use-sccache: 'true'` therefore
  works on Ubicloud, where it previously sent every cache write to a service
  the proxy does not serve. This action still adds no caches of its own.

- Bump the nested `setup-rust` pin to
  `7c9d66030879b504365202df90f439ea419e72bd`, which carries the
  `cache-provider` and `use-sccache` inputs along with the Node.js 24
  dependency revisions, and no longer archives the `target` tree. The Cargo
  cache keys and the effective `RUSTFLAGS` default are unchanged.

- Bump the nested `setup-rust` pin again to
  `14eb66098248084fe8072da519dda6fec2745df2` (shared-actions #546, #574). The
  sccache server now starts with a 60 s startup timeout, and a start that still
  fails falls back to an uncached build with a `sccache-fallback` warning
  instead of failing the job. The same revision carries the `SCCACHE_CONF`
  scanner fix, so a caller's multi-line TOML string that merely resembles the
  timeout key no longer suppresses the 60 s timeout. Only inputs with defaults
  were added (`expect-cache`, `sccache-cache-discriminator`, `install-mold`,
  `mold-version`, `save-cache`, `export-rustc-wrapper`); none is forwarded by
  this action.

### Fixed

- Pin `setup-rust` to the commit behind `setup-rust-v1`, so toolchain inputs
  and OS guards apply when invoked from external repositories.
- Resolve toolchains from the target repository before falling back to the
  action's bundled default: explicit input first, then `rust-toolchain.toml` or
  `rust-toolchain`, then manifest `rust-version`.

## [0.1.0] - 2025-09-10

### Added (0.1.0)

- Initial skeleton.
- Replace Bats smoke test with pytest version.
