# shared-actions

[![Ask DeepWiki](https://deepwiki.com/badge.svg)](
https://deepwiki.com/leynos/shared-actions)

GitHub Actions

## Available actions

| Name                              | Path                                                                               | Latest major |
| --------------------------------- | ---------------------------------------------------------------------------------- | ------------ |
| df12 duplication gate             | `.github/actions/df12-duplication`                                                 | unreleased   |
| df12 Skylos dead-code gate        | `.github/actions/df12-skylos`                                                      | unreleased   |
| Config-only changes               | `.github/actions/config-only-changes`                                              | unreleased   |
| Determine release modes           | `.github/actions/determine-release-modes`                                          | unreleased   |
| Ensure Cargo version              | `.github/actions/ensure-cargo-version`                                             | unreleased   |
| Export Cargo metadata             | `.github/actions/export-cargo-metadata`                                            | unreleased   |
| Export Postgres URL               | `.github/actions/export-postgres-url`                                              | v1           |
| Export Ubicloud cache credentials | `.github/actions/export-ubicloud-cache-credentials`                                | unreleased   |
| Fresh consumer                    | `.github/actions/fresh-consumer`                                                   | unreleased   |
| Fresh consumer admission          | `.github/actions/fresh-consumer-admit`                                             | unreleased   |
| Generate coverage                 | `.github/actions/generate-coverage`                                                | v1           |
| Install cargo-binstall            | `.github/actions/install-binstall`                                                 | unreleased   |
| Install makeutil                  | `.github/actions/install-makeutil`                                                 | unreleased   |
| Install mdtablefix                | `.github/actions/install-mdtablefix`                                               | unreleased   |
| Install Nixie                     | `.github/actions/install-nixie`                                                    | unreleased   |
| Install prover tools              | `.github/actions/install-prover-tools`                                             | unreleased   |
| Install tool                      | `.github/actions/install-tool`                                                     | unreleased   |
| Install Whitaker                  | `.github/actions/install-whitaker`                                                 | unreleased   |
| Install YAML lint tools           | `.github/actions/install-yaml-lint`                                                | unreleased   |
| Linux packages                    | `.github/actions/linux-packages`                                                   | unreleased   |
| macOS package                     | `.github/actions/macos-package`                                                    | unreleased   |
| Publish coverage baseline         | `.github/actions/publish-coverage-baseline`                                        | unreleased   |
| Ratchet coverage                  | `.github/actions/ratchet-coverage`                                                 | v1           |
| Release to PyPI (uv)              | `.github/actions/release-to-pypi-uv`                                               | unreleased   |
| Rust build release                | `.github/actions/rust-build-release`                                               | unreleased   |
| Report scheduled failure          | `.github/actions/report-scheduled-failure`                                         | unreleased   |
| Resolve workflow source           | `.github/actions/resolve-workflow-source`                                          | unreleased   |
| Setup Rust                        | `.github/actions/setup-rust`                                                       | v1           |
| Setup Windows GNU                 | `.github/actions/setup-windows-gnu`                                                | unreleased   |
| Report sccache statistics         | `.github/actions/sccache-report`                                                   | unreleased   |
| CI telemetry start                | `.github/actions/ci-telemetry-start`                                               | unreleased   |
| CI telemetry finish               | `.github/actions/ci-telemetry-finish`                                              | unreleased   |
| Stage release artefacts           | `.github/actions/stage-release-artefacts`                                          | unreleased   |
| Upload CodeScene Coverage         | `.github/actions/upload-codescene-coverage`                                        | v1           |
| Upload release assets             | `.github/actions/upload-release-assets`                                            | unreleased   |
| Validate Linux packages           | `.github/actions/validate-linux-packages`                                          | unreleased   |
| Windows package                   | [`./.github/actions/windows-package`](./.github/actions/windows-package/README.md) | unreleased   |

The latest major reflects the repository releases that include each action or
its own release tag. The `v1` tag predates some v1 releases. Pin the exact
commit that contains the action you need. Whitaker certification tags identify
tested installer versions and do not release the action.

See the [Install Nixie guide](docs/users-guide.md#install-nixie) for usage,
version inputs, and failure behaviour.

## Vendored helpers

These are scripts that a repository copies, not published actions.

- [`uv_gate`](uv_gate/README.md): runs `uv` offline-first with one bounded
  online step; see the
  [users' guide](docs/users-guide.md#uv_gate-the-vendored-uv-helper).

## Reusable workflows

| Name                             | Path                                         | Guide                                                                          |
| -------------------------------- | -------------------------------------------- | ------------------------------------------------------------------------------ |
| Dependabot auto-merge            | `.github/workflows/dependabot-automerge.yml` | [docs/dependabot-automerge-workflow.md](docs/dependabot-automerge-workflow.md) |
| Delayed PR comment               | `.github/workflows/delayed-pr-comment.yml`   | [docs/delayed-pr-comment-workflow.md](docs/delayed-pr-comment-workflow.md)     |
| Mutation testing (cargo-mutants) | `.github/workflows/mutation-cargo.yml`       | [docs/mutation-cargo-workflow.md](docs/mutation-cargo-workflow.md)             |
| Mutation testing (mutmut)        | `.github/workflows/mutation-mutmut.yml`      | [workflow guide][mutmut-workflow-guide], [users' guide][mutmut-user-guide]     |

[mutmut-workflow-guide]: docs/mutation-mutmut-workflow.md
[mutmut-user-guide]: docs/users-guide.md#python-mutation-testing-with-mutmut

## Documentation

Start with the [documentation contents](docs/contents.md) for usage guides,
maintainer guidance, and design references.

The Python release preparation infrastructure remains proposed:

- [Design](docs/python-release-preparation-design.md): boundaries and contracts.
- [Adoption guide](docs/python-release-adoption-guide.md): staged migration.
- [Roadmap](docs/roadmap.md): implementation and rehearsal tasks.

The crates.io trusted publishing infrastructure remains proposed:

- [Design](docs/crates-io-trusted-publishing-design.md): candidate receipts,
  publishing boundaries, and finalization.
- [Roadmap](docs/crates-io-trusted-publishing-roadmap.md): implementation and
  adoption tasks.

## Development

Format, validate and test the repository:

```sh
make fmt
make test
```
