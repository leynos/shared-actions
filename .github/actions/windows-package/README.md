# Windows package action

Build a WiX MSI from a prebuilt Windows application, license text (RTF) and
supporting documentation. The action codifies the workflow documented in the
repository guidance so that any job can produce a signed installer artefact
with one composite call.

## Features

- Installs the WiX CLI and UI extension on the runner.
- Resolves the MSI version from an explicit input or a tagged Git reference.
- Builds a single-file MSI (`EmbedCab="yes"`) from supplied WiX authoring or a
  generated template that installs the provided application and supporting
  files.
- Optionally uploads the generated MSI via `actions/upload-artifact`.

> [!IMPORTANT]
> This action **must** run on a Windows runner. The first step fails fast when
> `RUNNER_OS` is not `Windows`.

## Repository layout

The action expects the following project structure (paths may be overridden via
inputs):

```text
.
├─ installer/
│  └─ Package.wxs              # WiX authoring
└─ assets/
   ├─ MyApp.exe                # application binary
   ├─ LICENSE.rtf              # license text shown in the installer UI
   └─ README.pdf               # documentation shipped with the installer
```

The `installer/Package.wxs` authoring is optional—omit it when using the
default template and provide the executable (and optional additional files) via
the `application-path` and `additional-files` inputs.

## Inputs

| Name                     | Required | Default                | Description                                                                                                                                                                        |
| ------------------------ | -------- | ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `wxs-path`               | no       | `''`                   | Path to the WiX authoring file used to build the MSI. When omitted a default template is rendered.                                                                                 |
| `application-path`       | no       | `''`                   | Main executable or bundle to install. Append `\|relative\\path` to customize the install location.                                                                                 |
| `powershell-help-dir`    | no       | `''`                   | Pass the `powershell_help_dir` output from stage-release-artefacts to embed the module and its locale directories. Omit for sidecars. Incompatible with `wxs-path`.                |
| `additional-files`       | no       | `''`                   | Additional `source\|relative\\path` mappings (one per line) to include in the installer.                                                                                           |
| `product-name`           | no       | `''`                   | Product name used by the generated template when `wxs-path` is omitted.                                                                                                            |
| `manufacturer`           | no       | `''`                   | Manufacturer string embedded by the generated template.                                                                                                                            |
| `install-dir-name`       | no       | `''`                   | Optional install directory name (defaults to a sanitized product name).                                                                                                            |
| `description`            | no       | `''`                   | Installer description stored in MSI summary information when templating.                                                                                                           |
| `upgrade-code`           | no       | `''`                   | Optional UpgradeCode GUID. A deterministic GUID is derived when omitted.                                                                                                           |
| `architecture`           | no       | `x64`                  | Architecture supplied to `wix build` (`x86`, `x64`, or `arm64`).                                                                                                                   |
| `version`                | no       | _auto_                 | Version embedded in the MSI. Defaults to a numeric tag-derived value or `0.0.0`.                                                                                                   |
| `dotnet-version`         | no       | `8.0.x`                | .NET SDK version installed before running WiX.                                                                                                                                     |
| `wix-tool-version`       | no       | _latest_               | Specific version of the `wix` .NET global tool to install.                                                                                                                         |
| `wix-extension`          | no       | `WixToolset.UI.wixext` | WiX extension coordinate loaded during the build.                                                                                                                                  |
| `wix-extension-version`  | no       | `''`                   | Version suffix appended to the extension coordinate. When omitted, the action auto-matches the installed WiX CLI major version (for example `WixToolset.UI.wixext/7` with WiX v7). |
| `output-basename`        | no       | `MyApp`                | Base name used when creating the MSI file.                                                                                                                                         |
| `output-directory`       | no       | `out`                  | Directory where the MSI artefact is created.                                                                                                                                       |
| `license-plaintext-path` | no       | `''`                   | Optional path to a UTF-8 (with or without BOM) plain text license                                                                                                                  |
|                          |          |                        | that will be converted to RTF using the default Calibri 11 pt                                                                                                                      |
|                          |          |                        | template.                                                                                                                                                                          |
| `license-rtf-path`       | no       | `''`                   | Output path for the generated license RTF when converting from                                                                                                                     |
|                          |          |                        | plain text. Defaults to replacing the input suffix with `.rtf`.                                                                                                                    |
| `upload-artefact`        | no       | `true`                 | When `true`, publishes the MSI using `actions/upload-artifact`.                                                                                                                    |
| `artefact-name`          | no       | `msi`                  | Name of the uploaded artefact.                                                                                                                                                     |

## Outputs

| Name       | Description                                                 |
| ---------- | ----------------------------------------------------------- |
| `version`  | Version value resolved for the build (after tag stripping). |
| `msi-path` | Absolute path of the generated MSI file.                    |

## Usage

```yaml
jobs:
  package:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4

      - name: Build WiX MSI
        uses: ./.github/actions/windows-package
        with:
          application-path: dist/win/MyApp.exe
          additional-files: |
            docs/manual.pdf|docs/manual.pdf
          product-name: MyApp
          manufacturer: Example Org
          output-basename: MyApp
          architecture: x64
          # version: "1.2.3"               # optional override
          # upload-artefact: 'false'       # disable artefact upload if not needed
```

In WiX authoring, reference the preprocessor variable supplied via
`-dVersion=...` using the `$(var.Name)` form expected by the WiX preprocessor:

```xml
<Package Version="$(var.Version)">
```

The `$(var.Version)` preprocessor expression resolves to the version string the
action passes via `-dVersion=...`, ensuring the MSI `Package` uses the same
value that appears in the generated filename.

When `version` is omitted the action inspects `GITHUB_REF_TYPE` and
`GITHUB_REF_NAME`. Tag refs are accepted with or without a leading `v` or `V`,
and may be a bare `major.minor.build` triple (the minor and build segments are
optional) or carry a valid SemVer pre-release suffix or build metadata—for
example `1.2.3`, `v1.2.3`, or `v0.1.0-beta1`. Malformed suffixes, such as an
empty pre-release (`1.2.3-`) or an empty identifier (`1.2.3-beta..exp`), do not
parse. All other refs—branches and tags that do not parse this way—fall back to
`0.0.0`.

Semver pre-release identifiers and build metadata (for example the `-beta1` in
`v0.1.0-beta1` or the `+abc123` in `1.2.3+abc123`) cannot be represented in an
MSI ProductVersion, so the action strips them and logs a warning; the MSI
carries the release triple (`0.1.0`) while the full semver remains available in
the tag and artefact metadata.

Because pre-release and build-metadata-bearing versions collapse to the same
numeric ProductVersion, the generated WiX authoring sets
`AllowSameVersionUpgrades="yes"` on `MajorUpgrade`, so installing an MSI whose
ProductVersion equals the installed one replaces the existing installation
rather than installing side by side. WiX reports ICE61 for this configuration
at build time; that warning is expected and benign.

MSI ProductVersion components must be integers where the major and minor
segments are `0–255` and the build segment is `0–65535`. Values outside those
ranges cause the action to fail fast so that WiX receives a valid version.

To display a license in the installer UI, either provide an RTF file directly
or add a UTF-8 plain text document and set `license-plaintext-path` so the
action converts it to RTF prior to invoking WiX. UTF-8 input with or without a
byte-order mark is accepted—the converter strips any BOM and renders the text
using Calibri 11 pt by default. When no explicit `license-rtf-path` is set the
generated file replaces the source suffix with `.rtf`, making it easy to refer
to a stable path from WiX authoring. For example:

```xml
<WixVariable Id="WixUILicenseRtf" Value="assets\LICENSE.rtf" />
```

## Release history

See [CHANGELOG.md](./CHANGELOG.md).
