# fresh-consumer-admit

Refuse to publish `.crate` files that a passing
[fresh-consumer](../fresh-consumer/README.md) candidate report does not cover.

## Inputs

| Name                  | Default | Description                                      | Required |
| --------------------- | ------- | ------------------------------------------------ | -------- |
| `report-path`         | (none)  | Report of a `source: candidate` run.             | Yes      |
| `candidate-directory` | (none)  | Directory of the `.crate` files to be published. | Yes      |

It has no outputs. It fails unless every library archive has the digest the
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
