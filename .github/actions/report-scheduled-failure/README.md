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
    if: ${{ always() && github.event_name == 'schedule' }}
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
job whose dependency failed is otherwise skipped. The job does not change the
result of the run, which stays red.

The `concurrency` group stops two runs from both opening an issue. GitHub keeps
one waiting job in a group and drops older waiting ones, so when several
reports for a lane overlap, a comment can be lost. The issue itself is not.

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
