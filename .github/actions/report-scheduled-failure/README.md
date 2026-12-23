# Report scheduled failure

Open an issue when a scheduled run fails, and keep one open issue for each
lane, so that a red mutation, compatibility or proof run does not go unnoticed.

- The first failure opens an issue.
- A later failure adds a comment to that issue while it stays open.
- A failure after the issue is closed opens a new issue.

Runs started by any other event are ignored, so a manual run that checks a fix
leaves the issue alone. The action never closes an issue.

## Inputs

| Name                | Type   | Default                        | Required | Description                                                                        |
| ------------------- | ------ | ------------------------------ | -------- | ---------------------------------------------------------------------------------- |
| `lane`              | string | none                           | yes      | Stable key for the work: lowercase letters, digits and single hyphens              |
| `needs`             | string | none                           | yes      | The calling job's `toJSON(needs)`; names the jobs that failed                      |
| `title`             | string | `Scheduled run failed: <lane>` | no       | Title for a new issue                                                              |
| `include-cancelled` | string | `"false"`                      | no       | `"true"` also reports a cancelled job, which is how GitHub ends one that times out |
| `github-token`      | string | `${{ github.token }}`          | no       | Token that writes the issue; the job needs `issues: write`                         |

## Outputs

| Name           | Description                                                                 |
| -------------- | --------------------------------------------------------------------------- |
| `action`       | `created`, `commented`, `already-reported`, `not-scheduled` or `no-failure` |
| `issue-number` | The issue written to or matched; empty when nothing was reported            |

## Usage

Add one job after the scheduled work. It checks nothing out, and it is the only
job that can write issues.

```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-cargo.yml@<commit-sha>

  report-failure:
    needs: mutation
    if: >-
      ${{ always() && github.event_name == 'schedule'
      && contains(needs.*.result, 'failure') }}
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      issues: write
    concurrency:
      group: report-failure-mutation-testing
      cancel-in-progress: false
    steps:
      - uses: leynos/shared-actions/.github/actions/report-scheduled-failure@<commit-sha>
        with:
          lane: mutation-testing
          needs: ${{ toJSON(needs) }}
```

List every job that matters under `needs`. `always()` is required, because a
job whose dependency failed is otherwise skipped. The reporting job does not
change the result of the run, which stays red.

Keep the `contains` condition. The `concurrency` group stops two runs from both
opening an issue, but GitHub keeps only one waiting job in a group and cancels
an older one. The condition lets only failed runs join the group, so a report
that is cancelled while waiting always has another failure's report before and
after it. A comment can be lost that way, but the issue is still opened. If
successful runs could join, one could displace the only report of a failure.

### Several jobs, or jobs that can time out

One reporting job can cover a workflow with several lanes of proof, such as
Loom and Stateright. The issue names the jobs that failed. GitHub cancels a job
that reaches its time limit, so a workflow whose jobs can time out accepts
cancelled jobs in both the condition and the input:

```yaml
jobs:
  loom:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@<commit-sha>
      - run: make loom

  stateright:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@<commit-sha>
      - run: make stateright

  report-failure:
    needs: [loom, stateright]
    if: >-
      ${{ always() && github.event_name == 'schedule'
      && (contains(needs.*.result, 'failure')
      || contains(needs.*.result, 'cancelled')) }}
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      issues: write
    concurrency:
      group: report-failure-model-checks
      cancel-in-progress: false
    steps:
      - uses: leynos/shared-actions/.github/actions/report-scheduled-failure@<commit-sha>
        with:
          lane: model-checks
          needs: ${{ toJSON(needs) }}
          include-cancelled: "true"
```

To give each kind of proof its own issue, add one reporting job for each, with
its own `needs`, `lane` and `group`.

## Adopting an existing issue

The action finds its issue by a hidden marker in the issue body, not by title.
To make it use an open issue, add the marker to the end of that issue's body:

```html
<!-- scheduled-failure lane=mutation-testing -->
```

The issue must have been opened by GitHub Actions, or by an owner, member or
collaborator of the repository. A marker that anyone else writes, in an issue
or a comment, is ignored.

## Limits

An action inside a workflow cannot report a workflow that never starts, such as
one with invalid YAML or a schedule that GitHub has disabled.

See [CHANGELOG](CHANGELOG.md).
