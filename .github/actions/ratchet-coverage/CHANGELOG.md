# Changelog

## Unreleased

- Report baseline restore and save outcomes in metrics, a notice and the job
  summary, including skipped and failed operations.

- Never save the ratchet baseline on `pull_request` or `pull_request_target`,
  including when `publish-baseline: always` is set. Regression tests evaluate
  the shipped save condition through the composite fragment harness against a
  recording sink.

- Add a `ratchet-floor` input (default 85, a number from 0 to 100). A baseline
  above the floor may fall while coverage stays at or above it, with a warning
  for a drop of more than one point; a baseline at or below the floor stays a
  strict ratchet with no tolerance. `ratchet-floor: 0` restores the previous
  behaviour, except that figures are now compared as exact decimals.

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
- Install `cargo-llvm-cov` from the tool manifest at 0.9.0 instead of
  `cargo-binstall` at 0.6.24, for the same reason as `generate-coverage`: cargo
  1.100 nightlies use Cargo's new build-dir layout, which 0.6.24 cannot read
  and 0.9.0 can. The installer is the same manifest-driven script.
- Refuse a `publish-baseline` that is neither `auto` nor `always`, before the
  action restores anything. A condition can only decide whether a step runs, so
  a typo would otherwise read as `auto` and stop publication silently.

- By default, publish the baseline only on a push to `refs/heads/main`, with
  the same `publish-baseline` input and default as `generate-coverage`. The
  save step had no event guard, so any run that reached it published, including
  a `workflow_dispatch` measuring warm caches and a push to a branch other than
  the trunk.

- Pin every `actions/cache` reference to the v6.1.0 commit
  `55cc8345863c7cc4c66a329aec7e433d2d1c52a9` in place of the moving `v4` tag.
  The tag breaks the repository's SHA-pinning policy, and the older releases it
  can resolve to are not intercepted by a transparent runner cache, so their
  saves became wasted upload.
- Stop the ratchet baseline freezing after its first write. "Restore baseline"
  and "Save baseline" both used the full `actions/cache` action against the
  constant key `ratchet-baseline-<os>`, so the key had two writers and, being
  immutable, could only ever be written once. The pair now uses the
  `actions/cache/restore` and `actions/cache/save` sub-actions against a
  run-scoped key, with a shared `ratchet-baseline-<os>-` prefix as the
  restore-key, so every run persists a fresh baseline that later runs recover.

## v1.0.6

- Overwrite existing `cargo-llvm-cov` installation using `--force` to avoid
  failures when the binary is restored from cache.

## v1.0.5

- Round coverage values to two decimals before comparison to avoid failures from
  minor floating-point differences.
- Provide clearer error messages when `cargo` commands fail.

## v1.0.4

- Switch to `cargo-llvm-cov` for coverage generation.

## v1.0.3

- Remove Linux-only gating, so the action runs on all runners.

## v1.0.2

- Skip gracefully on non-Linux runners.

## v1.0.1

- Add the `args` input and include it in the tarpaulin command.
- Validate numeric coverage values before comparison.
- Handle integer coverage values in output parsing.

## v1.0.0

- Initial version with caching and baseline ratcheting.
