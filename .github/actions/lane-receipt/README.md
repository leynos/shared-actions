# Lane receipt

Compare a pull request lane with an earlier green run on the same ref. Run in
record-only mode during adoption. Never skip a required check based only on an
Actions cache entry. Anyone able to populate the same cache can write a
matching file.

## Inputs

| Name       | Type        | Default | Description                                                                                      | Required |
| ---------- | ----------- | ------- | ------------------------------------------------------------------------------------------------ | -------- |
| lane       | string      | none    | Unique job and matrix identity                                                                   | yes      |
| manifest   | JSON string | none    | All lanes and their tracked inputs                                                               | yes      |
| definition | string      | none    | Immutable tool, image and environment identities                                                 | yes      |
| outcome    | string      | empty   | Empty plans the lane. Otherwise report green, red, cancelled, retried, infrastructure or reused. | no       |

## Outputs

| Name     | Description                                          |
| -------- | ---------------------------------------------------- |
| decision | Advisory `reuse` for an exact match, otherwise `run` |

## Usage

Use a normal PR merge checkout with Python 3.11 or later. Give each lane a
complete manifest, including executable documentation. Shell patterns are case
sensitive and `*` crosses directories. The lane named `*` affects everyone.
Every tracked entry must belong to a lane. Unclaimed files force execution.
Changes under `.github/` always affect every lane.

```yaml
permissions:
  contents: read
jobs:
  checks:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
      - uses: ./.github/actions/lane-receipt
        id: plan
        with:
          lane: checks
          definition: ubuntu-24.04-python-3.14
          manifest: '{"checks":["*"]}'
      - run: make check-fmt
      - uses: ./.github/actions/lane-receipt
        if: always()
        with:
          lane: checks
          definition: ubuntu-24.04-python-3.14
          manifest: '{"checks":["*"]}'
          outcome: ${{ cancelled() && 'cancelled' || failure() && 'red' || 'green' }}
```

Record only genuinely executed successes as green. For retries inside a step
supply `retried`. Run attempts after the first cannot seed receipts. Report
infrastructure failures separately. Leave the merge checkout intact through
recording. A cancelled runner may omit the final summary.

The key covers Git modes, object IDs and names, manifest, selector code,
workflow, repository, ref, runner platform and caller definition. Cache
eviction, partial matches, missing files and other events yield `run`. The
summary identifies the original run and attempt on a match. Cache entries
retain the first green for that key. Job summaries preserve later observations.
Audit manifest coverage against real reads and compare recommendations with
full runs before deciding whether to enable reuse. Keep main pushes and release
jobs outside this experiment.

See the [changelog](CHANGELOG.md).
