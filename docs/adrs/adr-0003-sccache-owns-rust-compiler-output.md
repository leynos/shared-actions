# ADR 0003: sccache owns Rust compiler output

**Status:** Accepted **Date:** 2026-09-03

## Context

The `setup-rust` and `generate-coverage` composite actions each archived a Cargo
`target` tree with `actions/cache` whenever the caller used the default
`github` cache provider. `setup-rust` archived
`target/${{ env.BUILD_PROFILE }}` and keyed the archive by the same placeholder.
`BUILD_PROFILE` is never set anywhere in this repository, so that path
resolved to a bare `target/` and the key never varied by profile.
`generate-coverage` archived the whole `target` tree.

Repositories across this estate build in at least two shapes. Lint and test
builds produce a debug or dev-fast tree built with the Cranelift backend and
linked with mold. Coverage builds produce an instrumented
`target/llvm-cov-target` tree, which must use the LLVM backend because
Cranelift has no `-C instrument-coverage` equivalent.

A single `target` archive can only capture one of those shapes. It is
invalidated on almost every change, and it costs multi-gigabyte restore and
save transfers: the rstest-bdd pilot measured 3.65 GB moved in about 121 s. It
also duplicates work that sccache already performs, because both actions can
enable sccache through `use-sccache`.

Measurements show sccache alone is sufficient. Whitaker run 33744418209
(coverage under `-C instrument-coverage`) and Cuprum run 33677926269
(Cranelift-built Whitaker lints) each report `Non-cacheable compilations 0`, so
LLVM-debug, Cranelift, and instrumented objects coexist in one sccache store
keyed by compiler flags.

## Decision

Neither Rust action archives a `target` tree. sccache is the sole owner of
compiler output.

`setup-rust` caches the registry index, downloaded archives and Git
dependencies under a profile-agnostic key. The new prefix excludes old archives
that contain unpacked sources (issue #804). The action uses the key
`${{ runner.os }}-cargo2-${{ hashFiles('rust-toolchain.toml', '**/Cargo.lock') }}`,
with a matching `${{ runner.os }}-cargo2-` restore prefix. `generate-coverage`
caches the `cargo-binstall`, `cargo-llvm-cov`, and `cargo-nextest` binaries
alongside the registry and Git index, under its existing key.

The `cache-provider` boundary is unchanged. `external` still disables the
actions' own archive caches so a caller such as an Ubicloud or Namespace cache
volume owns those paths, and the coverage action still leaves ratchet-baseline
paths under their separate GitHub cache.

That decision changed no sccache wiring; the addendum below records what had to
change afterwards. `SCCACHE_CACHE_SIZE` remains documentation rather than a
manifest input, because the actions select the GitHub Actions sccache backend
by default (`SCCACHE_GHA_ENABLED=true`), which GitHub bounds by its own
per-repository limit rather than by the local-disk value. A caller who sets
that variable, or who points `SCCACHE_DIR` at their own storage, keeps their
choice and with it the local-disk limit.

## Consequences

Cache restore and save transfers shrink to the dependency archives. Compiler
output is served from one sccache store that holds every build shape, so a
coverage run no longer evicts the lint tree or vice versa.

A cold sccache store costs a full rebuild, where a matching `target` archive
would previously have avoided one. The measured non-cacheable counts show that
case is rare in practice, and the archive rarely matched the current shape
anyway.

Coverage keeps the LLVM codegen backend. mold remains usable as the linker for
instrumented builds.

Callers that self-manage a local sccache directory should raise
`SCCACHE_CACHE_SIZE` above the 10 GiB default so one store holds both build
shapes.

## Implementation Notes

`.github/actions/tests/test_no_target_cache.py` enforces this decision. It
loads both manifests, selects the steps that invoke `actions/cache` or its
`restore` and `save` sub-actions, and fails if any `path` entry contains
`target` as a complete path segment. A companion assertion requires the Cargo
registry to remain cached, so the contract cannot pass by the cache steps
disappearing.

## Addendum, 2026-09-04: what sccache needs to own anything

This decision made sccache the owner of compiler output and removed the
`target` archive that had been standing in for it. It assumed sccache was
working. It was not, for two reasons that surfaced only once the archive was
gone and the cost became visible.

`mozilla-actions/sccache-action` installs sccache and exports `SCCACHE_PATH`.
It exports neither `RUSTC_WRAPPER`, without which Cargo never routes
compilation through sccache, nor `SCCACHE_GHA_ENABLED`, without which sccache
writes to a local disk directory that nothing persists between jobs. A consumer
relying on `setup-rust` therefore had an installed binary, no wrapper, and no
durable cache, while every log line reported sccache as enabled. Chutoro
measured zero compile requests, then 3,836 requests at a 0.18 % hit rate once
the wrapper landed.

`setup-rust` now exports both. The positions are load-bearing:
`SCCACHE_GHA_ENABLED` before the sccache-action steps and `RUSTC_WRAPPER` after
them, because it needs `SCCACHE_PATH`, which they produce. Neither can move. A
caller's own values win in both cases.

The backend export sits first because `GITHUB_ENV` reaches only the next step,
and sccache binds its backend once, at server start. The action now starts that
server itself, in a `run:` step that is the last of its sccache steps, so the
moment the cache is bound has a name, an outcome and a position the manifest
can hold. Before that it was a side effect of whichever client command happened
to run first.

The sccache-action steps start no server; measurement on Ubicloud (runs
33854048777 and 33854213968) showed that what they do instead is write
`ACTIONS_CACHE_SERVICE_V2=on` to `GITHUB_ENV`. On a GitHub-hosted runner that
is correct. On Ubicloud it overrode the empty value
`export-ubicloud-cache-credentials` published, and the proxy serves v1, so
every write went to the wrong service. The action therefore records the
caller's value before those steps and restores it after them (`#441`). Owning
compiler output turns out to require not only the two exports but the server
start and that restore: four positions, none of which can move.

The decision itself stands: sccache owns compiler output, and no `target`
archive returns. This records that owning it requires the two exports, which
the original decision took for granted.

## Addendum, 2026-09-06: `cargo-binstall` leaves the coverage cache

`generate-coverage` no longer provisions `cargo-binstall`: `cargo-llvm-cov` is
installed from the tool manifest at 0.9.0 by `install_cargo_llvm_cov.py`, and
`cargo-nextest` already came from its own pinned release, so nothing in the
action shells out to `cargo binstall`. The "Ensure cargo-binstall" step is
removed and `~/.cargo/bin/cargo-binstall` is dropped from the Cargo cache
paths, which now cover the `cargo-llvm-cov` and `cargo-nextest` binaries, the
registry and the Git index. The cache key and the `cache-provider` boundary are
unchanged, and the decision stands: sccache owns compiler output and no
`target` archive returns (`#470`).

## Addendum, 2026-09-24: the backend is selected by runner

The Decision above says the actions select the GitHub Actions sccache backend
by default. `setup-rust` now selects the backend by runner instead: Ubicloud's
proxy when `ACTIONS_CACHE_URL` names a private address literal and a runtime
token is present; on any other runner with a runtime token, local disk under
`${{ runner.temp }}/sccache`, which the action restores and saves through
`actions/cache`; and plain local disk under nektos/act or with no service. The
GitHub Actions backend is selected only when a caller enables it. A caller's
own switch or directory still wins.
[ADR 0005](adr-0005-runner-aware-sccache-backend.md) records that decision.
This one stands: sccache owns compiler output, and no `target` archive returns.

## References

- Issue `#424`, PR `#425`
- Issues `#437`, `#439` and `#441`, PRs `#438` and `#440`
- PR `#470`
- `docs/developers-guide.md`, "Rust action cache ownership"
- `docs/users-guide.md`, "Rust cache ownership"
