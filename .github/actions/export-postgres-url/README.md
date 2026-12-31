# Export Postgres URL

Set `POSTGRES_TEST_URL` for later steps in the same job.

## Inputs

| Name  | Type   | Default | Description                                     | Required |
| ----- | ------ | ------- | ----------------------------------------------- | -------- |
| `url` | String | None    | A non-empty connection string without CR or LF. | Yes      |

## Outputs

| Environment variable | Description                                 |
| -------------------- | ------------------------------------------- |
| `POSTGRES_TEST_URL`  | The literal input appended to `GITHUB_ENV`. |

The action declares no step outputs. Invalid input fails before writing.

## Usage

```yaml
steps:
  - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683
  - uses: ./.github/actions/export-postgres-url
    with:
      url: ${{ secrets.POSTGRES_TEST_URL }}
  - run: test -n "$POSTGRES_TEST_URL"
```

See the [release history](CHANGELOG.md).
