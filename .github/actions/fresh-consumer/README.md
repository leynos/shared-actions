# fresh-consumer

Build each published library the way a new resolver-2 workspace would: at the
library's declared `rust-version`, from its packaged archive, with no inherited
lockfile or resolver setting, and with a real use of its API.

A locked minimum-version job does not show this, because a consumer does not
inherit the library's lockfile. The design is in
[section 5.7](../../../docs/crates-io-trusted-publishing-design.md#57-fresh-consumer).

## Declare the check

Add a table to each published library's `Cargo.toml`, and keep the canary files
inside the package:

```toml
[package.metadata.df12.consumer]
canary = "consumer/canary.rs"      # a program with `fn main`
run = true                         # false builds it without running it
no-default-features = true         # also build without default features
dependencies = { clap = { version = "4", features = ["derive"] } }
siblings = ["example-macros"]      # workspace packages a consumer names too
internal-features = [{ name = "loom-tests", reason = "test-only" }]

[[package.metadata.df12.consumer.feature-sets]]
name = "diesel"
features = ["diesel-support"]      # may also set default-features, canary
```

`canary` and `no-default-features` are required. Default features are always
checked. Every feature that enables an optional dependency, and every feature
that holds `dependency/feature` or `dependency?/feature`, must be in the
default features, in a feature set, or in `internal-features` with a reason,
and not in both of the last two. A feature reached through one of those counts
as checked, except that `dependency/feature` counts for the feature
`dependency` only when that dependency has an optional declaration for every
platform. A feature set names the library's own features; to check
`dependency/feature`, give the library a feature that enables it. Unknown keys
fail. The canary must use the library and each sibling: an unused dependency
fails the build, and the canary cannot allow the lint away.

## Inputs

| Name                  | Type   | Default                      | Description                                                        | Required |
| --------------------- | ------ | ---------------------------- | ------------------------------------------------------------------ | -------- |
| `source`              | string | `workspace`                  | `workspace` (package the checkout), `candidate`, or `registry`.    | No       |
| `manifest-path`       | string | `Cargo.toml`                 | Workspace manifest, for `workspace` and `registry`.                | No       |
| `candidate-directory` | string | (empty)                      | Directory of `.crate` files, for `candidate`.                      | No       |
| `packages`            | string | (empty)                      | For `registry`: `name` or `name@version` entries; empty means all. | No       |
| `report-path`         | string | `fresh-consumer-report.json` | Where to write the JSON report.                                    | No       |

_Table 1: Inputs of `fresh-consumer`._

No input selects a toolchain, resolver, feature set, or canary.

## Outputs

| Name          | Description         |
| ------------- | ------------------- |
| `report-path` | Path of the report. |
| `verdict`     | `pass` or `fail`.   |

_Table 2: Outputs of `fresh-consumer`._

The `registry` source looks up only packages whose `publish` setting permits
crates.io, unless `packages` names them.

A library with no table is a warning, except for the `candidate` source, where
it fails. A declared library with no `rust-version` fails.

## Pull requests

Put no `if:` on the step or job. In a pull request the `workspace` source skips
itself, and passes, only when none of the changed files is a manifest, a
toolchain or Cargo setting, a workflow or action, a deleted file, or part of a
library's package. If it cannot list the changes, for example because the base
commit cannot be fetched from a private repository, it runs the full check.
Release and scheduled runs never skip.

## Usage

Run it in its own small job on a GitHub-hosted runner, with `contents: read`
and no publishing credential. Pin the action by commit SHA.

```yaml
steps:
  - uses: actions/checkout@<commit-sha>
    with:
      persist-credentials: false
  - uses: leynos/shared-actions/.github/actions/fresh-consumer@<commit-sha>
```

In a release, check the packaged candidate in one job, then package again in
the publishing job and admit the archives immediately before upload. A
different archive is refused:

```yaml
jobs:
  consumer:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit-sha>
        with:
          persist-credentials: false
      - run: cargo package --no-verify
      - uses: leynos/shared-actions/.github/actions/fresh-consumer@<commit-sha>
        with:
          source: candidate
          candidate-directory: target/package
          report-path: ${{ runner.temp }}/consumer-report.json
      - uses: actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a # v7.0.1
        with:
          name: consumer-report
          path: ${{ runner.temp }}/consumer-report.json
  publish:
    needs: consumer
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit-sha>
        with:
          persist-credentials: false
      - uses: actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c # v8.0.1
        with:
          name: consumer-report
          path: ${{ runner.temp }}/consumer
      - run: cargo package --no-verify
      - uses: leynos/shared-actions/.github/actions/fresh-consumer-admit@<commit-sha>
        with:
          report-path: ${{ runner.temp }}/consumer/consumer-report.json
          candidate-directory: target/package
      # Upload only after this point.
```

Whether repackaging in another CI job reproduces the same bytes has not yet
been shown; the pilot will measure it.

## Requirements

Generated consumers and their build output go in the runner's temporary
directory, or the system one when Cargo configuration sits above the runner's,
and are removed afterwards.

A Linux runner with `rustup`, `git`, and Python 3.11 or newer. Toolchains are
installed as each declared floor needs them.

## Release history

See [CHANGELOG.md](CHANGELOG.md).
