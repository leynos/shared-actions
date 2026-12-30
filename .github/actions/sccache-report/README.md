# sccache-report

Prints sccache's statistics after a build, writes them as text and JSON, adds
them to the job summary, and stands down when [`setup-rust`](../setup-rust)
reports that the sccache server fell back to an uncached build.

## Why it exists

With `setup-rust` at shared-actions #546 a server that will not start within
its 60 s timeout no longer fails the job: the action clears `RUSTC_WRAPPER`,
raises a `sccache-fallback` annotation and sets its `sccache-status` output to
`fallback`. A server that never started has no statistics: with no server,
`sccache --show-stats` does not start one (`sccache --zero-stats` does) and
prints empty default statistics, a table of zeros for a job that never used the
cache, which reads as a wrapper that never reached the compiler. Every consumer
that read statistics after the build carried the same guard by hand. This
action owns it once.

It cannot live inside `setup-rust`: the statistics exist only after the build,
when `setup-rust` has long finished, and a composite action has no post step.

## Usage

```yaml
- uses: leynos/shared-actions/.github/actions/setup-rust@<sha>
  id: setup-rust
- run: cargo build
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

Set `artifact-name: sccache` to retain `stats.json` and `stats.txt` after log
truncation. The action appends the job ID and a random suffix to distinguish
matrix jobs and repeated calls. On fallback or when sccache is unavailable,
nothing is uploaded. Review the statistics before enabling upload because they
may include local paths and cache locations.

### Measuring the test phase

sccache's counters are cumulative from the server's start. Call the action
twice to split a job: once right after the build, with its own files and no
summary, and once at the end as above. `ci-telemetry-finish` subtracts the
first snapshot from the last to report the test phase's hit rate.

```yaml
- run: cargo build --workspace --tests
- uses: leynos/shared-actions/.github/actions/sccache-report@d26e53630893c942af44eb3db7efd4fcbe0c8093
  with:
    status: ${{ steps.setup-rust.outputs.sccache-status }}
    stats-file: sccache-stats-build.json
    text-file: sccache-stats-build.txt
    summary: 'false'
```

## Inputs

All inputs are strings and all are optional.

| Name          | Type   | Required? | Description                                                                                          | Default              |
| ------------- | ------ | --------- | ---------------------------------------------------------------------------------------------------- | -------------------- |
| status        | string | no        | The `sccache-status` output of setup-rust. `fallback` stands the action down; anything else reports. | `''`                 |
| backend       | string | no        | The `cache-backend` output of setup-rust, named in the summary.                                      | `''`                 |
| stats-file    | string | no        | Path the JSON statistics are written to. Must not contain a line break.                              | `sccache-stats.json` |
| text-file     | string | no        | Path the human-readable statistics are written to. Must not contain a line break.                    | `sccache-stats.txt`  |
| artifact-name | string | no        | Artefact name prefix. Empty disables upload.                                                         | `''`                 |
| summary       | string | no        | `true` appends the statistics to the job summary.                                                    | `true`               |

## Outputs

| Name       | Description                                                                                                    |
| ---------- | -------------------------------------------------------------------------------------------------------------- |
| reported   | `true` when statistics were written, `false` when the action stood down (a fallback, or no sccache on `PATH`). |
| stats-file | The JSON path when `reported` is `true`, else empty.                                                           |

A health check that reads the JSON conditions on `reported`, so the guard lives
here and not in each consumer. Standing down is reported as a notice titled
`sccache-report` and as
`metric sccache-report.outcome=<reported|fallback|not-installed>`. A run that
reports also logs `metric sccache-report.elapsed=<lt1s|lt10s|ge10s>`, the time
the two statistics calls took in three buckets, with no path or raw duration in
the line.
