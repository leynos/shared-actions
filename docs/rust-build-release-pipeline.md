# Design: A Modernized, Declarative Rust Build and Release Pipeline

## 1. System Goals

This document outlines a unified, modern design for a reusable Rust build and
release pipeline, intended for implementation within the `shared-actions`
repository and consumption by projects such as `netsuke`. The system's primary
goal is to replace the previous architecture, which relied on imperative Python
scripts, with a declarative, tool-centric workflow.

## 2. High-Level Architecture: Configuration as Code

The new architecture embraces the principle of "Configuration as Code". The
responsibility for *how* to build and package software is delegated to
specialized tools, while the developer's intent—*what* to build—is captured in
declarative configuration files.

This pipeline is composed of three core, best-in-class tools:

1. **`cross`**: A zero-setup cross-compilation tool for Rust. It transparently
   manages containerized build environments (via Docker or Podman) to provide
   the correct C toolchains, linkers, and system libraries for any given target
   triple.
2. **`clap_mangen`**: A utility for generating UNIX manual pages directly from
   a `clap`-based CLI definition. It is integrated into the build process via a
   `build.rs` script to ensure documentation is always synchronized with the
   application's interface.
3. **GoReleaser**: A powerful, multi-format release automation tool. It reads a
   single `.goreleaser.yaml` file to create archives (`.tar.gz`), Linux packages
   (`.deb`, `.rpm`), and other formats, as well as checksums and GitHub
   Releases.

Any necessary "glue" logic will be implemented in self-contained Python scripts
that use `uv` and PEP 723 to manage their dependencies, removing the need for
`actions/setup-python` in consuming workflows.

The workflow proceeds in two distinct stages:

1. **Build Stage**: A parallelized matrix job that uses `cross` to compile the
   Rust binary and its associated man page for each target platform. The
   resulting artefacts are uploaded for the next stage.
2. **Release Stage**: A single job that downloads all build artefacts, then
   orchestrates GoReleaser to package them into archives and distribution
   formats before creating a GitHub Release.

## 3. Detailed Component Design for Implementers

### 3.1 Build Stage: Cross-Compilation and Man Page Generation

The build stage is responsible for producing compiled binaries and
documentation. This is accomplished within a matrix job in the GitHub Actions
workflow.

#### 3.1.1 Cross-Compilation with `cross`

The primary build command will be
`cross build --release --target ${{ matrix.target }}`. The build job matrix
defines the full set of target platforms, including Linux, macOS, and FreeBSD.
macOS targets run on `macos-latest` runners or an image with the Apple SDK
because `cross` cannot build them on Linux. Each matrix entry also declares
`os`, `arch`, and `runs-on` values, so the compiled binary and man page can be
staged under `dist/<project>_<os>_<arch>/` before upload. This matches the
paths expected by GoReleaser.

```yaml
# .github/workflows/release.yml (excerpt)
jobs:
  build:
    strategy:
      matrix:
        include:
          - target: x86_64-unknown-linux-gnu
            os: linux
            arch: amd64
            runs-on: ubuntu-latest
          - target: aarch64-unknown-linux-gnu
            os: linux
            arch: arm64
            runs-on: ubuntu-latest
          - target: x86_64-apple-darwin
            os: darwin
            arch: amd64
            runs-on: macos-latest
          - target: aarch64-apple-darwin
            os: darwin
            arch: arm64
            runs-on: macos-latest
          - target: x86_64-unknown-freebsd
            os: freebsd
            arch: amd64
            runs-on: ubuntu-latest
    runs-on: ${{ matrix.runs-on }}
    steps:
      - uses: actions/checkout@v4
      - name: Setup Rust toolchain
        uses: ./.github/actions/setup-rust
        with:
          toolchain: stable
      - name: Install cross
        if: matrix.os != 'darwin'
        run: |
            cargo install --locked cross --version ">=0.2.5" || \
            cargo install --locked cross \
              --git https://github.com/cross-rs/cross --tag v0.2.5
      - name: Build binary and man page
        run: |
          if [ "${{ matrix.os }}" = "darwin" ]; then
            rustup target add ${{ matrix.target }}
            cargo build --release --target ${{ matrix.target }}
          else
            cross build --release --target ${{ matrix.target }}
          fi
      - name: Stage artefacts
        run: |
          mkdir -p dist/netsuke_${{ matrix.os }}_${{ matrix.arch }}
          cp target/${{ matrix.target }}/release/<binary-name> \
            dist/netsuke_${{ matrix.os }}_${{ matrix.arch }}/
          cp \
            target/generated-man/${{ matrix.target }}/release/<manpage-name>.1 \
            dist/netsuke_${{ matrix.os }}_${{ matrix.arch }}/
      - name: Upload artefacts
        uses: actions/upload-artifact@v4
        with:
          name: dist_${{ matrix.os }}_${{ matrix.arch }}
          path: dist/netsuke_${{ matrix.os }}_${{ matrix.arch }}
```

#### 3.1.2 Man Page Generation via `build.rs`

Man page generation will be automated via a `build.rs` script in the consuming
project, using `clap_mangen`.

**`Cargo.toml` Configuration:**

```toml
# In consuming repository (e.g., netsuke/Cargo.toml)
[build-dependencies]
clap = { version = "4", features = ["derive"] }
clap_mangen = "0.2"
time = { version = "0.3", features = ["formatting"] }
```

**`build.rs` Implementation:**

The script must generate the man page under
`target/generated-man/<TARGET>/<PROFILE>/<bin>.1` and honour
`SOURCE_DATE_EPOCH` for reproducible builds. Cargo provides the hash-dependent
`OUT_DIR`, the target triple as `TARGET`, and the build profile as `PROFILE`.
The script derives the stable `target/` root from `OUT_DIR`: explicit
`--target` builds use `target/<triple>/<profile>/build/<crate>-<hash>/out`,
while default builds use `target/<profile>/build/<crate>-<hash>/out`.

```rust
// In consuming repository (e.g., netsuke/build.rs)
use clap::CommandFactory;
use clap_mangen::Man;
use std::{env, fs, path::PathBuf};
use time::{format_description::well_known::Iso8601, OffsetDateTime};

// Import the CLI definition from the main application crate.
#[path = "src/cli.rs"]
mod cli;

fn main() -> std::io::Result<()> {
    // Rebuild when CLI, manifest, or build logic changes; respect
    // reproducible builds.
    println!("cargo:rerun-if-changed=src/cli.rs");
    println!("cargo:rerun-if-changed=Cargo.toml");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=SOURCE_DATE_EPOCH");

    let out_dir = PathBuf::from(env::var_os("OUT_DIR").ok_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::NotFound, "OUT_DIR not set")
    })?);
    let target = env::var("TARGET")
        .map_err(|err| std::io::Error::new(std::io::ErrorKind::Other, err))?;
    let profile = env::var("PROFILE")
        .map_err(|err| std::io::Error::new(std::io::ErrorKind::Other, err))?;

    let profile_dir = out_dir.ancestors().nth(3).ok_or_else(|| {
        std::io::Error::new(
            std::io::ErrorKind::Other,
            format!("unexpected OUT_DIR structure: {}", out_dir.display()),
        )
    })?;
    let profile_parent = profile_dir.parent().ok_or_else(|| {
        std::io::Error::new(
            std::io::ErrorKind::Other,
            format!("unexpected OUT_DIR structure: {}", out_dir.display()),
        )
    })?;
    let target_root =
        if profile_parent.file_name().and_then(|name| name.to_str())
            == Some(target.as_str())
        {
            profile_parent.parent().ok_or_else(|| {
                std::io::Error::new(
                    std::io::ErrorKind::Other,
                    format!("unexpected OUT_DIR structure: {}", out_dir.display()),
                )
            })?
        } else {
            profile_parent
        };
    let man_dir = target_root
        .join("generated-man")
        .join(&target)
        .join(&profile);
    fs::create_dir_all(&man_dir)?;

    let cmd = cli::command();
    let date = env::var("SOURCE_DATE_EPOCH")
        .ok()
        .and_then(|s| s.parse::<i64>().ok())
        .and_then(|ts| OffsetDateTime::from_unix_timestamp(ts).ok())
        .and_then(|dt| dt.format(&Iso8601::DATE).ok())
        .unwrap_or_else(|| "1970-01-01".to_string());
    let man = Man::new(cmd).date(date);
    let mut buffer: Vec<u8> = Default::default();

    man.render(&mut buffer)?;
    fs::write(man_dir.join("netsuke.1"), buffer)?;

    Ok(())
}
```

The staging action first reads the deterministic `target/generated-man` path.
It still falls back to Cargo's legacy `OUT_DIR`-based
`target/<triple>/release/build/*/out/` path for build scripts that have not yet
been updated.

#### Man-Page Discovery

By default, `skip-man-page-discovery: 'false'` keeps the staging step on the
`clap_mangen` path: it discovers and stages the man page from
`target/generated-man/<target>/release/<bin>.1`, falls back to
`target/<target>/release/build/*/out/<bin>.1`, and writes `man-path` to
`GITHUB_OUTPUT`.

Set `skip-man-page-discovery: 'true'` only when a caller generates man pages in
a separate post-build step, such as `cargo-orthohelp`. In that mode man-page
discovery is skipped entirely, the caller's workflow must stage and validate
the man page after `cross build`, and no `man-path` output is emitted.

> [!NOTE]
> Deterministic man page paths decouple release staging from Cargo's
> content-addressed build directories. This prevents staging failures when
> multiple build artefacts share the same hash-named output directory.

Figure: Sequence of `build.rs` generating a man page during `cargo build`.

```mermaid
sequenceDiagram
  autonumber
  actor Dev as Developer/CI
  participant Cargo as cargo build/test
  participant BuildRS as build.rs
  participant CLI as cli::command()
  participant Mangen as clap_mangen
  participant FS as target/generated-man

  Dev->>Cargo: Build rust-toy-app
  activate Cargo
  Cargo->>BuildRS: Execute build script
  activate BuildRS
  BuildRS->>CLI: cli::command()
  CLI-->>BuildRS: clap::Command
  BuildRS->>BuildRS: build_date(SOURCE_DATE_EPOCH)
  BuildRS->>Mangen: Man::new(Command).render()
  Mangen-->>BuildRS: Man bytes
  BuildRS->>FS: Write rust-toy-app.1
  deactivate BuildRS
  Cargo-->>Dev: Build complete (binary + manpage)
  deactivate Cargo
```

#### 3.1.3 Caller-Controlled `RUSTFLAGS`

The nested `actions-rust-lang/setup-rust-toolchain` step exports
`RUSTFLAGS="-D warnings"` whenever `RUSTFLAGS` is unset, and an ambient
`RUSTFLAGS` overrides Cargo's `build.rustflags`. Projects that need specific
flags — for example a required `-Z` flag such as `-Zpolonius=next` — could not
get them honoured. The `rust-build-release` action's `rustflags` input exists
to solve this: an "Export caller RUSTFLAGS" step runs before toolchain setup
and is skipped entirely when the input is empty.

Precedence favours a pre-existing `RUSTFLAGS`, including one deliberately set
to the empty string, which always wins over the input. The guard uses
`[[ ${RUSTFLAGS+x} ]]` rather than `[[ -v RUSTFLAGS ]]`, because macOS runners
ship Bash 3.2, which cannot parse the `-v` conditional primary.

The value is passed to the step via an environment variable and written to
`GITHUB_ENV` with a randomly generated heredoc delimiter, verified absent from
the value. This prevents a caller-supplied value that happens to contain the
delimiter from terminating the block early and having its remainder parsed as
further environment-file commands.

### 3.2 Release Stage: Declarative Packaging with GoReleaser

The release stage uses the `goreleaser/goreleaser-action` to unify packaging.

#### 3.2.1 `.goreleaser.yaml` Configuration

A `.goreleaser.yaml` file defines the release process. It will use GoReleaser's
`prebuilt` builder and its `nfpms` integration for `.deb` and `.rpm`. For macOS
and FreeBSD `.pkg` formats, where native support is lacking, it will use custom
build hooks to invoke system packaging tools.

```yaml
# .goreleaser.yaml
project_name: netsuke
before:
  hooks:
    - test -f dist/netsuke_linux_amd64/netsuke.1
builds:
  - id: netsuke
    builder: prebuilt
    binary: netsuke
    goos:
      - linux
      - darwin
      - freebsd
    goarch:
      - amd64
      - arm64
    prebuilt:
      path: "dist/{{.ProjectName}}_{{.Os}}_{{.Arch}}/netsuke"

archives:
  - id: default
    files:
      - src: "dist/{{.ProjectName}}_{{.Os}}_{{.Arch}}/netsuke"
        dst: "netsuke"
      - src: "dist/{{.ProjectName}}_{{.Os}}_{{.Arch}}/*.1"
        dst: "."
      - LICENSE
      - README.md

checksum:
  name_template: "checksums.txt"

# Native support for Linux packages.
nfpms:
  - id: packages
    package_name: netsuke
    formats:
      - deb
      - rpm
    # ... metadata (maintainer, description, etc.)
    contents:
      - src: "dist/{{.ProjectName}}_{{.Os}}_{{.Arch}}/netsuke"
        dst: /usr/bin/netsuke
      - src: "dist/{{.ProjectName}}_{{.Os}}_{{.Arch}}/*.1"
        dst: /usr/share/man/man1/
```

#### 3.2.2 Release Job Workflow

The release job downloads all artefacts and invokes GoReleaser. Separate steps
will be required on dedicated runners for the custom packaging.

```yaml
# .github/workflows/release.yml (excerpt)
  release:
    runs-on: ubuntu-latest
    needs: build
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v4
      - name: Download all build artefacts
        uses: actions/download-artifact@v4
        with:
          path: dist
          pattern: dist_*
          merge-multiple: true
      - name: Run GoReleaser
        uses: goreleaser/goreleaser-action@v5
        with:
          version: latest
          args: release --clean
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

### 3.3 Self-Contained Scripting with `uv` and PEP 723

Helper scripts will be self-contained using `uv` and embedded PEP 723
dependency metadata, eliminating the need for `actions/setup-python` in
consumer workflows.

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["plumbum", "typer"]
# ///
import typer
from plumbum.cmd import cross
# ... script logic ...
```

## 4. Multi-Layered Testing Strategy

### 4.1 Unit Testing

Unit tests for Python scripts will mock the `run_cmd` function to verify that
high-level tools (`cross`, `goreleaser`) are invoked with the correct
arguments. These tests must be executable on a local developer machine without
a CI environment or container runtime.

### 4.2 Local End-to-End (E2E) Testing Harness

A new local testing harness will be created using `pytest`. This harness will:

- Create a temporary directory structure mimicking a GitHub Actions environment.
- Populate it with fixture files (e.g., a toy pre-compiled binary).
- Execute the Python helper scripts against this local environment.
- Use mocks for external commands (`cross`, `goreleaser`, `pkgbuild`) to assert
  they are called with the expected arguments based on the fixture state.

This provides a vital intermediate testing layer between isolated unit tests
and a full CI run.

### 4.3 CI End-to-End (E2E) Testing

The primary validation will occur in the `shared-actions` repository's own CI
workflow, simulating a release of the dedicated `rust-toy-app`.

The E2E test job will:

1. Execute the full workflow using the local, in-repository versions of the
   actions.
2. Download all package artefacts (`.deb`, `.rpm`, `.pkg`).
3. On a Linux runner, install the `.deb` package using `sudo dpkg -i` and
   verify the installation by checking the binary's presence and executability,
   and the man page's accessibility.
4. For other package formats (`.rpm`, `.pkg`), the test will perform an
   inspection (`rpm -qip`, `pkgutil --payload-files`, `pkg info -l`) to verify
   contents and metadata, as a full installation may require a dedicated runner
   OS.

## 5. Implementation Roadmap

### Phase 1: Project Scaffolding and E2E Test Setup

- [x] Create a minimal "toy" Rust application (`rust-toy-app`) within
  `shared-actions`. This app will have a `clap` CLI and a `build.rs` for man
  page generation, serving as the target for all E2E tests.
- [ ] Create a skeleton `rust-build-release`.
- [x] Validate man-page generation via Rust `assert_cmd` integration tests.
- [x] Wire a CI workflow that runs
      `cargo +<default toolchain> test --manifest-path
  rust-toy-app/Cargo.toml` for this crate. The default toolchain is defined in `
  .github/actions/rust-build-release/TOOLCHAIN_VERSION`.

```yaml
# .github/workflows/rust-toy-app.yml
name: rust-toy-app
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/setup-rust
        with:
          toolchain: <default-toolchain>
      - run: cargo test --manifest-path rust-toy-app/Cargo.toml
```

#### Phase 2 Design Decisions

- The `rust-toy-app` crate exposes a `clap`-based CLI to act as a simple E2E
  test target.
- Man pages are generated in `build.rs` via `clap_mangen`, ensuring the CLI and
  documentation stay synchronized.
- Build script derives the man page date from `SOURCE_DATE_EPOCH` using the
  `time` crate for reproducible output.
- An `assert_cmd` integration test runs `cargo build` and asserts the build
  script emitted a man page under `target/generated-man/<target>/<profile>/`.
- The crate provides a `command()` helper returning `clap::Command` for use by
  the build script.
- Testing includes a unit test for greeting logic and an `assert_cmd`
  integration test for the binary.
- A GitHub workflow (`.github/workflows/rust-toy-app.yml`) runs the crate's
  tests on push and pull request using the `setup-rust` action with the
  repository's default toolchain.
- The crate targets Rust 2024 edition and sets `rust-version = 1.89` to define
  the MSRV.
- The crate is not published (`publish = false`) and the build script emits
  `cargo:rerun-if-changed` for `src/cli.rs`, `Cargo.toml`, and `build.rs`, plus
  `cargo:rerun-if-env-changed=SOURCE_DATE_EPOCH`, to regenerate the man page
  when the CLI, metadata, or reproducible-build epoch changes.
- Windows x86_64 and aarch64 builds run on `windows-latest` with the GNU
  toolchain; when `cross` is available, the action relies on its bundled
  targets instead of invoking `rustup`.
- Prerequisite on Windows runners: install a GNU linker (MSYS2 MinGW‑w64
  toolchains) or Zig so `cross`/`cargo` can link `*-pc-windows-gnu` without
  Docker.
- The build helper defaults `CARGO_TARGET_*_LINKER` to the rustup-provided GNU
  linker so host builds resolve against the bundled GCC runtime; when a cross
  linker (for example, `llvm-mingw`) is present on `PATH`, an explicit
  `CARGO_TARGET_*_LINKER` for that target takes precedence.

### Phase 2: Toolchain Integration and Build Modernization

- [x] Create a `rust-build-release` action using `setup-rust` from this repo and
  `cross`, then integrate this into the CI workflow for a single target:
  `x86_64-unknown-linux-gnu`.
- [x] Ensure the CI workflow verifies that the action generates a man page
  via the build script.
- [x] Validate that a `cross build` command successfully produces both the
  binary and the man page artefact.
- [x] Construct any required Python helper scripts using the self-contained
  `uv` and PEP 723 pattern.
- [x] Enable the Linux aarch64 branch of the CI workflow.
- [x] Enable the Windows x86_64 and aarch64 branches of the CI workflow using
  a Windows runner and GNU toolchain, leveraging cross for aarch64 binaries.
- [x] Provision a Windows linker (MSYS2 MinGW‑w64 or Zig) on the runner to
  satisfy `*-pc-windows-gnu` linking.

#### Design Decisions

- The `rust-build-release` action is a composite action that first invokes the
  repository’s `setup-rust` action, then installs `cross` if it is absent.
- The action delegates compilation to a Python script (`main.py`) that installs
  `cross` on demand and runs `cross build --release`. It verifies container
  availability via `docker info`/`podman info` and falls back to `cargo` when
  no usable runtime is detected.
- The helper script now installs or upgrades `cross` before checking container
  availability so Windows GNU builds have the tool even when they later fall
  back to `cargo`; regression tests cover the install path when no runtime is
  present.
- Windows runners install `cross` from the published GitHub release archive to
  avoid compiling the crate with MinGW toolchains that lack the GCC runtime
  libraries; other platforms continue to use `cargo install` with a crates.io
  fallback to the tagged git release.
- The Windows installer verifies the MSVC tarball against the independent
  [reviewed SHA-256 pin](../.github/actions/rust-build-release/README.md#windows-cross-provisioning)
  before extraction. It validates the archive members and binary version
  before atomic replacement. Only archive unavailability permits the locked
  Cargo fallback. An integrity or format failure stops the build.
- Target validation and toolchain resolution moved into a dedicated
  `action_setup.py` helper so the composite action can reuse the logic and the
  test suite can exercise the failure modes directly.
- When running on Windows GNU toolchains, the action exports
  `CARGO_TARGET_*_LINKER` variables pointing at the rustup-provided GNU bin
  directory so host builds never accidentally pick up LLVM-Mingw shims, while
  cross targets still use any discovered `*-w64-mingw32-gcc` binaries on `PATH`.
- Podman detection inspects `podman info` capabilities and refuses to treat the
  runtime as available when `CAP_SYS_ADMIN` is missing, preventing container
  attempts on GitHub-hosted runners that cannot launch nested network stacks.
- Windows GNU targets install the default toolchain appended with the
  `-x86_64-pc-windows-gnu` triple and install targets via `rustup` only when
  building with `cargo`; cross builds skip explicit target installation. When
  cross containers are unavailable, the workflow downloads an `llvm-mingw`
  release to supply the required `aarch64-w64-mingw32` linker.
- Workflows select the crate to build via a `project-dir` input because
  `uses:` steps cannot set a `working-directory`.
- CI executes the action against the `rust-toy-app` crate for the
  `x86_64-unknown-linux-gnu` and `aarch64-unknown-linux-gnu` targets,
  validating both the release binary and man page outputs.

### Phase 3: Declarative Packaging and Local Testing

- [ ] Create the initial `.goreleaser.yaml` configuration for `.deb` and `.rpm`,
  and add the necessary steps to the action to call GoReleaser.
- [ ] Add custom packaging scripts for macOS `.pkg` and FreeBSD `.pkg` and
  integrate them into the action.
- [ ] Develop the local E2E packaging test harness using `pytest` and fixtures
  to validate Python script logic against a simulated file system.

### Phase 4: Full Workflow Automation and CI E2E Testing

- [ ] Provide comprehensive documentation on implementing a full parallel build
  matrix (Linux, macOS, and FreeBSD) and a final, dependent release job.
- [ ] Implement the comprehensive CI E2E testing strategy.
- [ ] Deprecate and remove the legacy `build-rust-binary` and
  `build-rust-package` actions.
