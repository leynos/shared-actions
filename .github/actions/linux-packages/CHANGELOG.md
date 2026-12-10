# Changelog

## Unreleased

- Add the `additional-files` input. Callers can install files such as
  generated shell completions by providing one `source|destination` mapping per
  line. Sources are validated and resolved before packaging; destinations must
  be absolute and must not collide with, contain, or be contained by another
  packaged path. Destinations are lexically normalized before collision checks,
  and permission bits are preserved from the source. A source that is itself a
  package output under `outdir` is rejected before nFPM runs.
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
- Switch the packaging helper to Cyclopts-driven environment parsing and remove
  inline shell argument assembly.
- Initial release of the `linux-packages` composite action.
