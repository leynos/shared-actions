# Config-only changes

Report whether a pull request changes only repository configuration that no CI
job reads, so a caller can skip its paid build jobs and keep every required
check reporting.

## Inputs

| Name                | Description                                                                       | Required | Default               |
| ------------------- | --------------------------------------------------------------------------------- | -------- | --------------------- |
| `config-only-paths` | Newline-separated globs that count as config-only; empty selects the default list | no       | `""`                  |
| `extra-paths`       | Newline-separated globs appended to the list                                      | no       | `""`                  |
| `github-token`      | Token that reads the pull request's files; the job needs `pull-requests: read`    | no       | `${{ github.token }}` |

The default list is `.github/dependabot.yml`, `.github/ISSUE_TEMPLATE/**`,
`.github/PULL_REQUEST_TEMPLATE*`, `CODEOWNERS` (at the root, `.github/` or
`docs/`), `.github/FUNDING.yml` and `.coderabbit.yaml`. Workflow files are
never on it. `*` stays inside one path segment; `**` crosses segments.

## Outputs

| Name          | Description                                                                                                                                              |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `config-only` | `true` only on a pull request whose every changed file, and every renamed-from path, matches the list. `false` on every other event.                     |
| `reason`      | `all-config-only`, `has-other-changes`, `not-a-pull-request`, `no-changed-files`, `too-many-files` or `file-list-unavailable` (the last three fail open) |

## Usage

Gate each paid job with a job-level `if:`. A job skipped by `if:` reports as
passing, so a plain-named required check is never stranded.

```yaml
jobs:
  changes:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: read
    outputs:
      config-only: ${{ steps.classify.outputs.config-only }}
    steps:
      - id: classify
        uses: leynos/shared-actions/.github/actions/config-only-changes@<commit-sha>

  build-test:
    needs: changes
    if: needs.changes.outputs.config-only != 'true'
    runs-on: ubuntu-latest
    steps:
      - run: make test
```

A matrix job is different. A job-level `if:` that skips it reports the
unexpanded name (`build-test (${{ matrix.os }})`), so every expanded required
context stays pending. Add a shim job with the same `name:` template and matrix
that runs only when `config-only` is `true`, and give the real job the opposite
condition; exactly one of the two publishes each context.

A pull request that touches a workflow file is never config-only, so a change
to this gating always runs the full pipeline.

See [CHANGELOG](CHANGELOG.md).
