# fresh-consumer-admit

Refuse to publish `.crate` files that a passing
[fresh-consumer](../fresh-consumer/README.md) candidate report does not cover.

## Inputs

| Name                  | Type   | Default | Description                                      | Required |
| --------------------- | ------ | ------- | ------------------------------------------------ | -------- |
| `report-path`         | string | (none)  | Report of a `source: candidate` run.             | Yes      |
| `candidate-directory` | string | (none)  | Directory of the `.crate` files to be published. | Yes      |

_Table 1: Inputs of `fresh-consumer-admit`._

## Outputs

| Name   | Description               |
| ------ | ------------------------- |
| (none) | The action has no output. |

_Table 2: Outputs of `fresh-consumer-admit`._

It fails unless the directory holds exactly the archives the report lists,
binary-only packages included, and every library archive has the digest the
report records and was checked with the feature selections and toolchain that
archive declares.

## Usage

```yaml
steps:
  - uses: actions/checkout@<commit-sha>
  - uses: leynos/shared-actions/.github/actions/fresh-consumer-admit@<commit-sha>
    with:
      report-path: consumer-report.json
      candidate-directory: target/package
```

## Release history

See [CHANGELOG.md](CHANGELOG.md).
