# Changelog

All notable changes to the `sccache-report` action will be documented in this
file.

## Unreleased

- Allow callers to archive the JSON and text statistics per job.

- Add the action. It prints sccache's statistics (text and JSON), appends them
  to the job summary under the backend `setup-rust` chose, and stands down,
  with a notice and `reported=false`, when `setup-rust` reports `sccache-status`
  `fallback` or sccache is not on `PATH`. A consumer's health check conditions
  on `reported` instead of repeating the guard that keeps an uncached job from
  publishing a table of zeros.
- Document the post-build snapshot call (own `stats-file` and `text-file`,
  `summary: 'false'`) that `ci-telemetry-finish` uses to measure the test
  phase. No behaviour change.
