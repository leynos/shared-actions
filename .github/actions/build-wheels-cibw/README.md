# Build wheels with cibuildwheel

Build wheels for one matrix job from the current checkout and upload the
resulting `.whl` files as a GitHub Actions artefact.

The caller chooses the runner, checks out the source, installs any native
toolchains and configures ABI selection and wheel tests in `pyproject.toml` or
the job environment. Linux builds need a running container engine. The action
needs no publishing credentials. It neither reconciles release assets nor
publishes to PyPI.

## Inputs

| Name             | Type   | Default      | Description                                                  | Required |
| ---------------- | ------ | ------------ | ------------------------------------------------------------ | -------- |
| `python-version` | string | —            | Host interpreter for cibuildwheel (3.11 or later for 4.4.0). | Yes      |
| `cibw-arch`      | string | —            | Runner-specific `CIBW_ARCHS` selection.                      | Yes      |
| `artifact-name`  | string | —            | Unique GitHub artefact name per job.                         | Yes      |
| `cibw-skip`      | string | `pp*`        | Space-separated `CIBW_SKIP` patterns.                        | No       |
| `output-dir`     | string | `wheelhouse` | New directory under the workspace.                           | No       |
| `cibw-version`   | string | `==4.4.0`    | Numeric version comparisons such as `>=3.0,<4`.              | No       |

Use a single directory name beginning with a letter, digit or underscore.
Subsequent characters may also include dots and hyphens. An existing path fails
the build to prevent stale wheels from entering the upload. A version range
lets the resolved tool change between runs. Keep an exact version for
repeatable tool selection.

## Outputs

| Name | Description                                          |
| ---- | ---------------------------------------------------- |
| None | Download the workflow artefact by its supplied name. |

An unsuccessful build skips the upload. An empty wheel selection fails the
upload.

## Usage

This example uses a local copy of the action. In a consumer repository, replace
the local action path with a full commit reference to this repository. Choose
architecture names for the target platform, for example `aarch64` on Linux Arm
runners and `ARM64` on Windows Arm runners.

```yaml
jobs:
  wheels:
    permissions:
      contents: read
    strategy:
      matrix:
        include:
          - {os: ubuntu-latest, arch: x86_64}
          - {os: macos-latest, arch: arm64}
          - {os: windows-latest, arch: AMD64}
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: ./.github/actions/build-wheels-cibw
        with:
          python-version: '3.13'
          cibw-arch: ${{ matrix.arch }}
          artifact-name: wheels-${{ matrix.os }}-${{ matrix.arch }}
```

## Release history

See the [changelog](CHANGELOG.md).
