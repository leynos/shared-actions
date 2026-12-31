# Install nFPM

This internal helper installs nFPM for
[Linux packages](../linux-packages/README.md). Packaging workflows should use
that action directly.

The installer supports Linux and macOS on x86-64 and Arm64. It downloads nFPM
v2.44.1, verifies the archive against the release checksums and installs the
executable at `$RUNNER_TEMP/nfpm`. It appends `$RUNNER_TEMP` to `GITHUB_PATH`
so subsequent steps in the job can run `nfpm`.

## Inputs

| Name | Type | Default | Description | Required |
| ---- | ---- | ------- | ----------- | -------- |
| None | —    | —       | —           | —        |

## Outputs

| Name | Description |
| ---- | ----------- |
| None | —           |

## Local usage

```yaml
steps:
  - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
  - uses: ./.github/actions/install-nfpm
  - run: nfpm --version
```

## Release history

The helper ships with [Linux packages](../linux-packages/CHANGELOG.md).
