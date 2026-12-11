# Build macOS package

Build a distributable macOS installer package (`.pkg`) from a compiled CLI
binary along with optional man pages and licence documentation. The action
mirrors the manual `pkgbuild`/`productbuild` flow while keeping the logic in
repeatable Python scripts.

The action must run on a **macOS** runner. It validates the platform before
executing any packaging commands.

## Inputs

| Name                     | Type    | Description                                                                                           | Required | Default      |
| ------------------------ | ------- | ----------------------------------------------------------------------------------------------------- | -------- | ------------ |
| `name`                   | string  | Display name of the packaged CLI (also used for output filenames).                                    | yes      | –            |
| `identifier`             | string  | Reverse-DNS package identifier (for example `com.example.tool`).                                      | yes      | –            |
| `install-prefix`         | string  | Installation prefix within the target filesystem.                                                     | no       | `/usr/local` |
| `binary`                 | string  | Path to the compiled binary to install.                                                               | yes      | –            |
| `manpage`                | string  | Optional path to a man page (`.1`, `.1.gz`, etc.) to embed.                                           | no       | empty        |
| `license-file`           | string  | Path to the licence text copied into the package and optional UI.                                     | no       | `LICENSE`    |
| `additional-files`       | string  | Extra files to install beneath `install-prefix`, one `source\|relative/destination` mapping per line. | no       | empty        |
| `include-license-panel`  | boolean | Show the licence text inside the installer UI (requires `license-file`).                              | no       | `false`      |
| `version`                | string  | Override the package version. Defaults to the Git tag (`v*`) or falls back to the commit SHA.         | no       | derived      |
| `developer-id-installer` | string  | Developer ID Installer identity used with `productsign` for notarized packages.                       | no       | empty        |

## Outputs

| Name                     | Description                                                                  |
| ------------------------ | ---------------------------------------------------------------------------- |
| `version`                | Resolved version used for the package metadata.                              |
| `version-build-metadata` | Short commit SHA recorded when falling back to a default version.            |
| `pkg-path`               | Path to the generated installer archive (`dist/<name>-<version>.pkg`).       |
| `signed-pkg-path`        | Path to the signed installer archive when signing succeeds; empty otherwise. |

## Usage

```yaml
jobs:
  package:
    runs-on: macos-13
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

      - name: Build binary
        run: make build

      - name: Package CLI for macOS
        id: package
        uses: ./.github/actions/macos-package
        with:
          name: mytool
          identifier: com.example.mytool
          binary: dist/mytool
          manpage: docs/mytool.1
          license-file: LICENSE
          include-license-panel: true
          additional-files: |
            dist/completions/mytool.bash|share/bash-completion/completions/mytool
            dist/completions/_mytool|share/zsh/site-functions/_mytool
            dist/completions/mytool.fish|share/fish/vendor_completions.d/mytool.fish

      - name: Upload installer
        uses: actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a
        with:
          name: macos-pkg-${{ steps.package.outputs.version }}
          path: dist/*.pkg
```

## Behaviour

- Versions are automatically inferred from the triggering Git ref. Tags of the
  form `v1.2.3` resolve to `1.2.3`; other refs default to `0.0.0` while the
  short commit SHA is exposed separately via the `version-build-metadata`
  output.
- Payload contents are staged under `pkgroot/`, mimicking `/` on the target
  machine. The binary is installed under `<install-prefix>/bin/<name>`, an
  optional man page is compressed to
  `<install-prefix>/share/man/man<section>/<name>.<section>.gz`, and the
  licence is copied to `<install-prefix>/share/doc/<name>/LICENSE` when present.
- Extra payload files named by `additional-files` are copied beneath
  `<install-prefix>`. Each non-blank line is a `source|relative/destination`
  mapping; a missing or empty destination installs the source under
  `<install-prefix>` using its own filename. Every source must be an existing
  regular file outside the action's `.macos-package` staging paths (`pkgroot`,
  `build`, `Resources`, and `dist.xml`). Destinations must be relative, include
  a filename, stay beneath the prefix, and must not collide with the binary,
  man page, licence, or another extra file. Collision checks follow the payload
  volume's filename semantics, so a case-only alias is rejected on a
  case-insensitive volume and a canonically equivalent Unicode name is rejected
  on a normalization-insensitive volume. Staging refuses to overwrite an
  existing payload entry even when the comparison model does not recognise the
  alias. Source permissions are preserved, so executable helpers keep their
  mode.
- When `include-license-panel` is `true`, the action renders a Distribution XML
  and copies the licence text into `Resources/` so the installer shows a
  licence acceptance step.
- Providing `developer-id-installer` triggers `productsign`, producing
  `<name>-<version>-signed.pkg` alongside the unsigned archive.
- Set the optional `TAG_VERSION_PREFIX` environment variable to adjust the tag
  prefix stripped from `refs/tags/<tag>` when resolving versions. The default
  assumes tags formatted as `v1.2.3`.

Release history for the action is tracked in [CHANGELOG](CHANGELOG.md).
