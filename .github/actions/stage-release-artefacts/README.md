# Stage Release Artefacts

<!-- markdownlint-disable MD013 -->

Stage release artefacts using a Tom's Obvious, Minimal Language (TOML)
configuration file.

This action copies build artefacts into a staging directory, generates checksum
sidecar files, and exports paths and metadata as workflow outputs. It supports
glob patterns, template variables, and optional artefacts.

## Inputs

| Name                      | Description                                           | Required | Default   |
| ------------------------- | ----------------------------------------------------- | -------- | --------- |
| `config-file`             | Path to the TOML staging configuration file           | yes      | -         |
| `target`                  | Target key from the configuration file                | yes      | -         |
| `normalize-windows-paths` | Convert backslashes to forward slashes in outputs     | no       | `"false"` |
| `ps-module-name`          | PowerShell module sidecar directory name, when staged | no       | `''`      |

## Outputs

| Name                    | Description                                                                                           |
| ----------------------- | ----------------------------------------------------------------------------------------------------- |
| `artifact-dir`          | Absolute path to the directory containing staged artefacts                                            |
| `dist-dir`              | Absolute path to the parent distribution directory                                                    |
| `staged-files`          | Newline-separated list of staged file names                                                           |
| `artefact-map`          | JavaScript Object Notation (JSON) map of named outputs to their absolute paths                        |
| `checksum-map`          | JSON map of relative paths to checksum digests                                                        |
| `binary-path`           | Absolute path to the staged binary (when configured)                                                  |
| `man-path`              | Absolute path to the staged man page (when configured)                                                |
| `license-path`          | Absolute path to the staged licence file (when configured)                                            |
| `powershell_help_dir`   | Absolute path to the staged PowerShell module directory, or an empty string when no module was staged |
| `binstall-archive-path` | Absolute path to the cargo-binstall archive, when enabled                                             |

## Usage

### Basic usage

```yaml
- uses: ./.github/actions/stage-release-artefacts
  id: stage
  with:
    config-file: .github/release-staging.toml
    target: linux-x86_64

- name: Show staged files
  run: echo "${{ steps.stage.outputs.staged-files }}"
```

### Remote usage

```yaml
- uses: leynos/shared-actions/.github/actions/stage-release-artefacts@v1
  id: stage
  with:
    config-file: .github/release-staging.toml
    target: windows-x86_64
    normalize-windows-paths: "true"
```

## Configuration File Format

The optional `common.checksum_algorithm` defaults to `"sha256"`. Supply a
string naming a fixed-length hash available through Python’s `hashlib`, such as
`"sha512"`. Variable-length hashes such as SHAKE require an output length and
fail configuration validation before staging.

The staging configuration is a TOML file with `[common]` and `[targets.*]`
sections:

```toml
[common]
bin_name = "myapp"
dist_dir = "dist"
checksum_algorithm = "sha256"
staging_dir_template = "{bin_name}_{platform}_{arch}"

[[common.artefacts]]
source = "LICENSE"
destination = "LICENSE"
output = "license_path"
required = true

[[common.artefacts]]
source = "target/{target}/release/{bin_name}{bin_ext}"
output = "binary_path"

[targets.linux-x86_64]
platform = "linux"
arch = "x86_64"
target = "x86_64-unknown-linux-gnu"

[targets.windows-x86_64]
platform = "windows"
arch = "x86_64"
target = "x86_64-pc-windows-msvc"
bin_ext = ".exe"
```

### Template Variables

The following variables are available in `source`, `destination`, and
`staging_dir_template`:

| Variable        | Description                                 |
| --------------- | ------------------------------------------- |
| `{workspace}`   | GitHub workspace path                       |
| `{bin_name}`    | Binary name from config                     |
| `{dist_dir}`    | Distribution directory                      |
| `{platform}`    | Platform identifier (linux, windows, macOS) |
| `{arch}`        | Architecture identifier (x86_64, aarch64)   |
| `{target}`      | Rust target triple                          |
| `{bin_ext}`     | Binary extension (.exe on Windows)          |
| `{target_key}`  | The target key passed to the action         |
| `{source_name}` | Source file name (in destination templates) |
| `{source_path}` | Full source path (in destination templates) |

### Artefact Options

| Key                    | Type   | Default         | Description                                  |
| ---------------------- | ------ | --------------- | -------------------------------------------- |
| `source`               | string | (required)      | Path pattern to source file (supports globs) |
| `destination` / `dest` | string | `{source_name}` | Target filename in staging directory         |
| `output`               | string | -               | GitHub output key to export the staged path  |
| `required`             | bool   | `true`          | Whether missing source is an error           |
| `alternatives`         | list   | `[]`            | Fallback patterns if source not found        |

### Cargo-Binstall Archives

Set `[common.binstall]` or `[targets.<name>.binstall]` to create a tar.gz
archive suitable for `cargo-binstall` release metadata. The feature is opt-in;
targets without `enabled = true` keep the normal staging behaviour.

```toml
[common]
bin_name = "myapp"
dist_dir = "dist"
checksum_algorithm = "sha256"

[common.binstall]
enabled = true
manifest_path = "Cargo.toml"
archive_name = "{package_name}-{version}-{target}.tar.gz"
binary_source = "target/{target}/release/{bin_name}{bin_ext}"
binary_name = "{bin_name}{bin_ext}"
output = "binstall_archive_path"

[targets.linux-x86_64]
platform = "linux"
arch = "x86_64"
target = "x86_64-unknown-linux-gnu"
```

This creates an archive such as
`dist/myapp_linux_x86_64/myapp-1.2.3-x86_64-unknown-linux-gnu.tar.gz`, writes a
matching `.sha256` sidecar, and exports the path through
`binstall-archive-path`.

The Cargo manifest should publish compatible cargo-binstall metadata, for
example:

```toml
[package.metadata.binstall.overrides.'cfg(target_os = "linux")']
pkg-url = "{ repo }/releases/download/v{ version }/{ name }-{ version }-{ target }.tar.gz"
bin-dir = "{ bin }{ binary-ext }"
pkg-fmt = "tgz"
```

The action only creates release assets. It does not mutate `Cargo.toml`.

#### Cargo-Binstall Options

| Key             | Type   | Default                                       | Description                                                        |
| --------------- | ------ | --------------------------------------------- | ------------------------------------------------------------------ |
| `enabled`       | bool   | `false`                                       | Create the cargo-binstall archive                                  |
| `manifest_path` | string | `Cargo.toml`                                  | Cargo manifest used for package name, version, and binary metadata |
| `package_name`  | string | manifest package name                         | Override package name used in templates                            |
| `version`       | string | manifest package version                      | Override package version used in templates                         |
| `bin_name`      | string | common `bin_name`                             | Override binary name used in templates                             |
| `archive_name`  | string | `{package_name}-{version}-{target}.tar.gz`    | Archive filename in the staging directory                          |
| `binary_source` | string | `target/{target}/release/{bin_name}{bin_ext}` | Binary path or glob to include in the archive                      |
| `binary_name`   | string | `{bin_name}{bin_ext}`                         | Archive member name for the binary                                 |
| `output`        | string | `binstall_archive_path`                       | Internal GitHub output key mapped to `binstall-archive-path`       |

#### Cargo-Binstall Template Variables

The cargo-binstall templates support all standard staging variables plus:

| Variable         | Description                                                   |
| ---------------- | ------------------------------------------------------------- |
| `{package_name}` | Cargo package name, or `package_name` override                |
| `{version}`      | Cargo package version, including workspace-inherited versions |

Archive member names are validated before writing the tarball. Empty names,
absolute paths, parent traversal with `..`, and directory entries are rejected.

## PowerShell MAML sidecar artefacts

Declare generated PowerShell MAML files as individual target-specific artefacts
under the Windows target. Set `required = false` on each entry so Linux and
macOS runners can use the same staging configuration without failing when the
files are absent.

When a workflow provides `ps-module-name`, the action sets
`powershell_help_dir` to the absolute path of `artifact-dir/<module>`, but only
when at least one file was staged beneath that module directory.
`ps-module-name` must be a single module directory name. This action rejects
values of `"."` and `".."` and rejects any module name containing path
separators. It only accepts a single direct child module directory under
`artifact-dir`; otherwise, `powershell_help_dir` remains empty. Leave
`ps-module-name` empty for non-Windows targets. Downstream steps must guard on
`powershell_help_dir` being non-empty before using it. The action logs why the
value remains empty, including empty input, rejected module names, or no staged
files under the requested module directory.

MAML is not currently embedded in the Windows MSI. If MSI embedding is
required, open a separate issue against `windows-package`.

```toml
[targets.windows]
platform = "windows"
arch = "x86_64"
target = "x86_64-pc-windows-msvc"
artefacts = [
  { source = "target/orthohelp/{target}/release/powershell/MyTool/MyTool.psm1",
    dest = "MyTool/MyTool.psm1", required = false },
  { source = "target/orthohelp/{target}/release/powershell/MyTool/MyTool.psd1",
    dest = "MyTool/MyTool.psd1", required = false },
  { source = "target/orthohelp/{target}/release/powershell/MyTool/en-US/MyTool-help.xml",
    dest = "MyTool/en-US/MyTool-help.xml", required = false },
  { source = "target/orthohelp/{target}/release/powershell/MyTool/en-US/about_MyTool.help.txt",
    dest = "MyTool/en-US/about_MyTool.help.txt", required = false },
]
```

```yaml
- uses: leynos/shared-actions/.github/actions/stage-release-artefacts@<sha>
  id: stage_paths
  with:
    config-file: .github/release-staging.toml
    target: ${{ inputs.target }}
    ps-module-name: ${{ inputs.platform == 'windows' && 'MyTool' || '' }}
    normalize-windows-paths: ${{ inputs.platform == 'windows' }}

- name: Use PowerShell help sidecars
  if: ${{ steps.stage_paths.outputs.powershell_help_dir != '' }}
  run: echo "${{ steps.stage_paths.outputs.powershell_help_dir }}"

- name: Upload Windows sidecar artefacts
  if: inputs.platform == 'windows'
  uses: actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a
  with:
    name: mytool-windows-sidecar
    path: ${{ steps.stage_paths.outputs.artifact-dir }}
```

## Troubleshooting: PowerShell help output

`powershell_help_dir` is empty when `ps-module-name` is empty, rejected, or no
files were staged under the named direct child module directory. Valid module
names are single path segments only; `"."`, `".."` and names containing path
separators are rejected.

All exported paths are serialized with forward slashes. Downstream workflow
steps must guard on `powershell_help_dir` being non-empty before using it.

## Behaviour

1. **Directory setup**: Creates a clean staging directory (removes existing)
2. **Artefact resolution**: For each configured artefact:
   - Renders path templates with configuration context
   - Matches glob patterns or direct paths
   - Falls back to alternatives if primary source missing
3. **Staging**: Copies matched files to the staging directory
4. **Checksums**: Generates `.sha256` sidecar files for each staged artefact
5. **Cargo-binstall archive**: Optionally creates a tar.gz archive and checksum
6. **Output**: Exports paths and metadata to `GITHUB_OUTPUT`

### Path Resolution

- Relative paths are resolved from `GITHUB_WORKSPACE`
- Glob patterns select the newest matching file (by modification time)
- Windows paths are supported and normalized when using
  `normalize-windows-paths`

### Error Handling

The action fails when:

- Configuration file is missing or invalid
- Required artefact sources are not found
- Template variables reference undefined keys
- Destination paths escape the staging directory
- Cargo-binstall archive member names are unsafe
- Cargo-binstall archive creation is enabled and the binary source is missing

## Release History

See [CHANGELOG](CHANGELOG.md).
