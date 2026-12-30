# Developer's Guide

This document describes internal architecture and maintenance conventions for
the shared actions in this repository. It covers action-specific implementation
notes, public and internal APIs that affect contributors, concurrency
assumptions, and Makefile tool-resolution strategy.

## Spelling policy

Run `make spelling` to enforce en-GB-oxendict spelling. The gate regenerates
`typos.toml` from the live shared dictionary and the `typos.local.toml`
overlay, scans tracked Markdown with the pinned Typos release, and applies the
shared phrase corrections that Typos cannot express. Because the dictionary is
live, `typos.toml` must never be drift checked in continuous integration.

`TYPOS_CONFIG_BUILDER_VERSION` in the `Makefile` pins the
`typos-config-builder` release the gate runs (currently `v0.1.3`). Raise it
together with the regenerated `typos.toml`, never on its own.

The builder refreshes the untracked `.typos-oxendict-base.toml` cache and its
metadata only when the shared dictionary is newer, so the last fetched base
remains usable in a network-restricted checkout.

Keep repository-specific identifiers and deliberate quotations in
`typos.local.toml`. Never edit generated entries by hand; add narrow
repository-specific entries to the overlay instead.

## Architecture Decision Records

- [ADR 0002: Explicit ps-module-name for PowerShell sidecars](adrs/adr-0002-explicit-ps-module-name.md)
- [ADR 0003: sccache owns Rust compiler output](adrs/adr-0003-sccache-owns-rust-compiler-output.md)
- [ADR 0004: main owns CodeScene coverage](adrs/adr-0004-main-owns-codescene-coverage.md)
- [ADR 0005: setup-rust selects the sccache backend by runner](adrs/adr-0005-runner-aware-sccache-backend.md)
- [ADR 0006: install-whitaker installs binaries only](adrs/adr-0006-binary-only-whitaker-install.md)
- [ADR 0007: Four-tier Python linting architecture](adrs/adr-0007-python-linting-architecture.md)
- [ADR 0008: CI telemetry is a start action, a finish action and a file](adrs/adr-0008-ci-telemetry-start-and-finish.md)
- [ADR 0009: Do not reuse interpreter-bound uv script environments](adrs/adr-0009-prune-uv-script-environments.md)
- [ADR 0010: Install Merman from upstream prebuilt binaries](adrs/adr-0010-merman-binary-installation-trust.md)
- [ADR 0011: One shared mutation environment preflight](adrs/adr-0011-shared-mutation-preflight.md)
- [ADR 0012: Scoped mutmut runs use the caller's configured source scope](adrs/adr-0012-mutmut-scope-and-baseline-isolation.md)

## Python Coverage Venv Architecture

### Motivation

Earlier revisions of `run_python.py` invoked slipcover and coverage.py via
`uv run --with slipcover --with pytest --with coverage python ...`, which
re-resolved and reinstalled tooling on every invocation and could not cache the
interpreter reference within the same process.

### Lifecycle

`run_python.py` manages a dedicated throwaway virtual environment at
`.venv-coverage` in the working directory.

| Step | Function                    | Description                                                                                                      |
| ---- | --------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| 1    | `_find_coverage_python()`   | Locate the Python executable.                                                                                    |
| 2    | `_remove_coverage_venv()`   | Remove the venv or placeholder path.                                                                             |
| 3    | `_recreate_coverage_venv()` | Recreate the venv.                                                                                               |
| 4    | `_ensure_coverage_venv()`   | Sync project deps and install tooling.                                                                           |
| 5    | `_coverage_python_cmd()`    | Return the cached `plumbum.BoundCommand`, with the coverage environment's scripts directory prepended to `PATH`. |

`_find_coverage_python()` returns `None` when `.venv-coverage` is absent, is a
symlink, is a non-directory, or lacks a Python executable.
`_remove_coverage_venv()` uses `shutil.rmtree` for directories and
`Path.unlink` for files or symlinks. `_recreate_coverage_venv()` raises
`RuntimeError` if the executable is still absent after creation.
`_ensure_coverage_venv()` runs `uv sync --inexact --python <venv_python>` and
`uv pip install --python <venv_python> slipcover>=1.0.18 pytest pytest-xdist coverage`.
The `slipcover>=1.0.18` floor ensures the xdist plugin is present so
`pytest -n <workers>` runs merge per-worker coverage transparently; the
constraint also forces uv to upgrade any older slipcover installed earlier by
`uv sync`. `<venv_python>` is the absolute path inside `.venv-coverage`; it is
not resolved through symlinks before being passed to uv.
`_coverage_python_cmd()` uses `@lru_cache(maxsize=1)` and returns the cached
command for `<venv_python>` thereafter. The returned command carries an
environment in which the coverage environment's scripts directory -- the
directory containing the `.venv-coverage` interpreter -- is prepended to
`PATH`, with the inherited `PATH` following it. An executable that a test
creates and then runs therefore resolves against the coverage environment
rather than against whatever interpreter the runner's `PATH` finds first.

Binding that `PATH` to the command is not sufficient on its own. `run_cmd`
re-applies the process environment to every command it runs, which would
overwrite a `PATH` carried by the command before the subprocess starts, so the
coverage runs pass it explicitly as `env=coverage_child_env()`.
`coverage_child_env()` returns the process environment with the scripts
directory prepended, and `_coverage_venv_python()` memoizes the interpreter
path both it and `_coverage_python_cmd()` derive from, so the venv is created
once.

### Public API

<!-- markdownlint-disable MD013 -->
| Symbol                 | Signature                                                                                         | Role                                                                                                                                    |
| ---------------------- | ------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `coverage_cmd_for_fmt` | `(fmt, out, workers="", python_source="", interpreter="")`                                        | Build a slipcover command, optionally with `-n <workers>` for pytest-xdist and `--source <python_source>` to scope coverage collection. |
| `tmp_coveragepy_xml`   | `(out, interpreter="")`                                                                           | Generate temporary Cobertura XML.                                                                                                       |
| `main`                 | `(output_path, lang, fmt, github_output, baseline_file, pytest_workers=None, python_source=None)` | Run.                                                                                                                                    |
<!-- markdownlint-enable MD013 -->

`coverage_cmd_for_fmt` returns a `BoundCommand` for the requested format. When
`workers` is non-empty, it appends `-n <workers>` so pytest-xdist parallelizes
the run; an empty string preserves the historical serial pytest invocation.
`tmp_coveragepy_xml` yields a temporary XML path and removes it on exit. `main`
reads `GC_COVERAGE_PYTHON` once and passes it down as `interpreter`, through
the memoized venv helpers to `uv venv --python`; an empty value keeps uv's own
discovery, and an explicit one always rebuilds a leftover `.venv-coverage`,
which could sit on another Python than the one the baseline key names. `main`
resolves `pytest_workers` from the CLI option, falling back to the
`INPUT_PYTEST_WORKERS` environment variable and finally to `"auto"`. Accepted
values are `"auto"`, `"logical"`, a positive integer string, or `""` to disable
parallelism — `"0"` is rejected so that `""` stays the single canonical disable
mechanism. `main` resolves `python_source` the same way, from the
`--python-source` CLI option, falling back to the `INPUT_PYTHON_SOURCE`
environment variable and finally to `""`. A whitespace-only value is treated as
unset. A non-empty value is never split; it is emitted as a single `--source`
argument, placed before `--branch`, in the slipcover command that
`coverage_cmd_for_fmt` builds. `main` then runs slipcover, parses coverage, and
writes `GITHUB_OUTPUT`.

The pure `_parse_pytest_workers(raw)` helper replaces the former
`_normalize_pytest_workers` wrapper: it returns the normalized worker value and
raises `ValueError` for invalid input. CLI callers translate that exception to
their own command-line diagnostic. The removed `detect_host_target` helper is
not a supported runtime API; callers needing the platform-derived Rust host
default should use `runtime.DEFAULT_HOST_TARGET`.

### `python-source` validation

`main` reads the scope from its `--python-source` option or, failing that,
`INPUT_PYTHON_SOURCE`, which the composite action wires from its
`python-source` input. An unset, empty, or whitespace-only value disables
source scoping. A non-empty value is forwarded to Slipcover unchanged, as one
`--source` argument before `--branch`, but it is validated first.

Validation is split along the module's parse/resolve boundary.
`_python_source_entries()` is pure: it splits the value on commas exactly as
Slipcover does, stripping nothing, and raises `ValueError` naming the raw value
when any entry is empty, whitespace-only, or padded with whitespace, naming the
padded entries. `_resolve_python_source(python_source, repository_root)` adds
the check that reads the filesystem, against the root `main` passes it (the
working directory). It calls
`_sources_outside_repository(entries, repository_root)`, which is not pure: it
resolves the root and each entry, following symlinks. It refuses an absolute
entry, even one inside the repository, and one that resolves outside it through
`..` or a symlink. Resolution can itself fail, with `OSError` or, on Python
3.12, a `RuntimeError` for a symlink loop; `_resolve_python_source()`
translates both into `ValueError`, so every failure takes the same exit-2 path.
Because Slipcover resolves both the configured source and every candidate
filename before deciding whether a module is instrumentable, an escaping source
re-admits the foreign dependencies the boundary exists to exclude; containment
is therefore enforced rather than advisory.

All these failures are reported on stderr and exit with code 2, before the
coverage venv is created and before any coverage subprocess starts. Their
messages are held by snapshot in `test_scripts.py`.

### Concurrency Model

`run_python.py` runs as a single-threaded GitHub Actions step. The
`@lru_cache(maxsize=1)` on `_coverage_python_cmd()` therefore requires no
explicit synchronization; the cache is safe for the lifetime of the process.

### Broken-Venv Recovery

If `.venv-coverage` is present but its Python executable is absent (or a
non-directory placeholder occupies its path), `_recreate_coverage_venv()`
removes the directory and recreates it from scratch. The case is detected by
`_find_coverage_python()` returning `None` when the directory already exists.

### POSIX and Windows Layouts

`_find_coverage_python()` checks three candidate paths in order:

- `COVERAGE_VENV/bin/python` (POSIX)
- `COVERAGE_VENV/Scripts/python.exe` (Windows)
- `COVERAGE_VENV/Scripts/python` (Windows without extension)

On POSIX, `bin/python` is commonly a symlink to the base interpreter, for
example `/usr/bin/python3.12`. `_find_coverage_python()` deliberately returns
`Path.absolute()` rather than `Path.resolve()` so the action passes
`.venv-coverage/bin/python` to uv. Resolving that symlink would make
`uv pip install --python` target the externally managed system interpreter
instead of the throwaway coverage venv.

The helper logs each candidate at DEBUG level with the candidate path, absolute
path, resolved target, file status, and symlink status.
`_ensure_coverage_venv()` logs the candidate set and the exact Python path
passed to `uv sync` and `uv pip install` at INFO level so CI logs can identify
whether uv targeted the venv path or the base interpreter.

## Python process utilities and Linux package validation

The `validate-linux-packages` action, including its RPM validation, resolves the
`polythene` executable from `PATH`, unless the `polythene-path` input names a
script. The action does not install `polythene-isolate`: its `uv run` script
declares only its own dependencies, so the executable must already exist on the
runner or be supplied through `polythene-path`.

This repository's [`pyproject.toml`](../pyproject.toml#L21-L22) separately pins
the [`polythene-isolate` distribution](../pyproject.toml#L21-L22) to commit
`542c86ef4b83a5e5583afa4bec88b7c339851497` for local tooling and tests. That
pin does not determine which executable the action runs. Upstream
[PR 154](https://github.com/leynos/polythene/pull/154) explains that the PyPI
name `polythene` was not theirs to claim, so the distribution uses
`polythene-isolate`; the Python import package and console script remain
`polythene`. Declare the distribution name in project dependencies. In
production, the `validate-linux-packages` action runs `podman pull` for each
configured base image before Polythene uses it; `refresh-base-images` defaults
to `true` and can be set to `false` for a local-only image. This production
input is separate from the Linux package test helper's `refresh_registry_image`
option, which defaults to `false`; the Debian and RPM registry-image tests opt
in, while the helper's default path does not pre-pull.

### `linux-packages` content composition

The Linux package helper is split across five modules:

- `scripts/package.py` is the Cyclopts CLI and nFPM runner. It owns the ambient
  edges: environment parsing, the `LICENSE` lookup and additional-source
  resolution.
- `scripts/package_contents.py` plans and stages the package contents. It
  composes the binary, licence, man-page and additional-file entries.
- `scripts/additional_files.py` parses `source|destination` mappings, resolves
  and validates each source and destination, and builds the nFPM entries.
- `scripts/man_pages.py` plans man-page install paths and stages their gzipped
  copies.
- `scripts/packaging_errors.py` defines `PackagingError`.

`plan_package_contents(spec) -> PackageContentsPlan` is the planning step. It
validates man-page sources, checks destination collisions and returns the base
entries, additional entries and man pages without writing. It raises
`PackagingError` when a man page is missing or a destination conflicts.
Additional sources must already be resolved by `resolve_additional_sources`,
which `package.py` calls at the CLI edge. `stage_package_contents(plan)` is the
command: it writes the gzipped man pages and returns every nFPM content entry.

Additional sources are resolved strictly, their permission bits become the
manifest mode, and destinations are rejected when they duplicate, contain, or
are contained by an existing packaged path. The manifest sets
`disable_globbing: true`, so validated source names with glob characters are
literal.

`package_contents` is whitelisted for Skylos in `pyproject.toml` because
`package.py` imports its symbols through conditional type-checking and
direct-execution branches that Skylos cannot resolve.

`tests/test_additional_files.py` builds packages from a synthetic project and
inspects real `.deb` and `.rpm` payloads. The payload checks require `dpkg-deb`,
`rpm2cpio` and `cpio`; the Linux coverage lane installs them. Subprocess tests
run the script through `uv run`, exercising the same PEP 723 environment as the
action. `tests/test_package_contents.py` asserts that planning and entry
building leave the filesystem unchanged, and `tests/test_man_pages.py` checks
the staged gzip contents and the missing-page error.

[`cmd_utils.py`](../cmd_utils.py) converts Plumbum process errors to
`RunResult`; `_normalize_exit_code()` maps `None` or a value whose integer
conversion raises `ValueError` to exit code `1`. `_run_handler()` converts a
`TimeoutError` to `ProcessTimedOut`, retaining its message (or using
`Command timed out`) and the command's formatted arguments.

The coverage action's
[`process_error_to_run_result()`](../.github/actions/generate-coverage/scripts/cmd_utils_loader.py)
loads `cmd_utils` lazily through `_get_cmd_utils()`. If the loaded module
lacks that conversion function, the adapter raises `CmdUtilsImportError`, names
the missing symbol, and chains the original `AttributeError`.

## `macos-package` payload contract

`macos-package` stages a payload root under `.macos-package/pkgroot`, then runs
`pkgbuild` and `productbuild`. Its built-in inputs place the binary at
`bin/<name>`, the man page at `share/man/man<section>/<name>.<section>.gz`, and
the licence at `share/doc/<name>/LICENSE`. `additional-files` adds further
files beneath `install-prefix` using one `source|relative/destination` mapping
per line.

`prepare_payload.py` validates before it stages anything:

1. Split non-blank lines at the first `|`. An absent or empty destination falls
   back to the supplied source basename, taken before symlink resolution.
2. Require each source to be an existing regular file outside the action
   staging paths (`pkgroot`, `build`, `Resources`, and `dist.xml`). The
   `_staging_guard` policy module calls an injected `_filesystem_inspection`
   boundary to resolve every ancestor, symlink hop and hop ancestor; the
   write-capable `ScratchProber` probes run in an explicit command function
   called from `main`, and the guard itself makes only read-only decisions.
   Traversal keys pair each candidate's resolved parent directory with its raw
   final component, and the link walk is bounded, so relative cycles terminate
   without letting a differently spelled hop skip examination. Reset
   directories are compared by directory-entry identity without following a
   final symlink, and `dist.xml` is matched by its resolved parent directory
   plus the volume's filename-equivalence probe, so a spelling the volume
   treats as the same entry is rejected while a separately named hard link is
   not. A case or directory alias therefore cannot hide the source, while a
   reset that unlinks a staging symlink does not condemn the link's target.
   Inspection errors other than simple absence become `ActionError`s naming the
   path, so an unreadable source is never silently accepted.
3. Resolve each destination lexically beneath the fresh prefix, rejecting
   absolute paths, paths that escape the prefix, and destinations that end in a
   directory separator, `.` or `..`. The previous pkgroot is reset before
   staging, so following a stale symlink from it would stage the file somewhere
   other than the requested path.
4. Reject duplicate destinations and collisions with the binary, man page,
   licence, or another additional file, including parent/child nesting.
5. Copy each file with `shutil.copy2`, preserving its mode.

`main` validates sources and destinations before it resets the staging
directories or removes `dist.xml`, and creates the fresh prefix directory only
when staging begins. A rejected run therefore leaves the previous staging tree
untouched.

The property suite in `test_macos_package_properties.py` records the invariants
these checks must keep: an accepted destination is strictly beneath the
resolved prefix; the conflict decisions reject exactly the equal or nested
destination pairs; and candidate traversal over generated symlink chains and
cycles terminates within the hop bound. The example tables remain as named
regressions for the concrete cases.

Collision comparisons use the payload filesystem's semantics, which
`_volume_semantics` owns. Its `probe_volume_semantics_in_scratch()` creates
temporary entries in an isolated temporary directory on the same volume, runs
only when `additional-files` is non-empty, converts probe `OSError`s into
`ActionError`, and reports whether the filesystem compares names
case-insensitively, whether it treats canonically equivalent Unicode names as
the same file, and whether case folding expands one character into several, as
full Unicode folding does for `ß`. Its `comparison_path()` applies
Normalization Form D (NFD) before case folding and Normalization Form C (NFC)
afterwards when the probe reports those rules, so a case-only or
composed/decomposed alias cannot overwrite a staged file on APFS. When the
volume compares code points individually, a character whose lowercase form is
longer keeps its original spelling, so distinct names such as `Straße` and
`Strasse` remain distinct. A key match under `normalize_unicode` is only a
candidate duplicate: `probe_paths_equivalent()` recreates one destination in a
scratch directory on the payload volume and confirms the other names the same
entry before rejecting the mapping. Staging also refuses to copy onto an
existing payload entry, so a volume rule that the comparison keys do not model
cannot silently replace the binary, manual page, licence, or an earlier extra.
The macOS `rust-toy-app` lane expands the built product package with
`pkgutil --expand-full` and compares an added completion fixture with its
source.

## Makefile Tool Resolution

The `Makefile` resolves optional local tool installations before falling back
to bare names on `PATH`.

| Variable           | Default resolution order                                                                                     |
| ------------------ | ------------------------------------------------------------------------------------------------------------ |
| `UV`               | `~/.local/bin/uv` if present, otherwise `uv`                                                                 |
| `ACT`              | `~/go/bin/act` if present, then `~/.local/bin/act` if present, otherwise `act`                               |
| `ACTION_VALIDATOR` | `~/.bun/bin/action-validator` if present, then `~/.cargo/bin/action-validator`, otherwise `action-validator` |
| `MDLINT`           | `~/.bun/bin/markdownlint-cli2` if present, otherwise `markdownlint-cli2`                                     |
| `MAKEUTIL`         | `~/.cargo/bin/makeutil` if present, otherwise `makeutil`                                                     |

Override example:

```bash
make lint UV=uv
make test ACT=/usr/local/bin/act
```

## Python linting

The lint architecture has four tiers, recorded in
[ADR 0007](adrs/adr-0007-python-linting-architecture.md):

1. Ruff checks Python source and import hygiene.
2. action-validator checks GitHub Action metadata.
3. Whitaker checks the Rust action fixture with warnings denied.
4. Skylos checks production Python code for dead code.

`make lint` stops at the first failing tier. The CI lint step runs the same
target, so every pull request rejects unexplained production dead code.

The Rust fixture's cognitive complexity is gated by Whitaker's experimental
`macro_aware_cognitive_complexity` at `max_complexity = 9`, CodeScene's
ceiling, not by Clippy's `cognitive_complexity`, which scores after macro
expansion and so counts branching a macro generated. `rust-toy-app/dylint.toml`
opts in with `[whitaker] experimental = ["macro_aware_cognitive_complexity"]`.
Fix a finding by extracting named helpers, never by raising the threshold.

The Whitaker tier selects the aggregate `whitaker_suite` library
(`--lib whitaker_suite`). The rolling installer can expose a lint both as a
standalone library and through the suite, so `--all` registers the same lint
twice and fails the run. Selecting the suite keeps each lint registered once
without dropping coverage.

`make lint` first runs `make interrogate`, which needs `uv` and fails on any
Python definition without a docstring (and on any `MISSED` row, since the
percentage is rounded). The target runs `interrogate` at the version in
`INTERROGATE_VERSION` over `INTERROGATE_TARGETS`, so add a new Python directory
or root module to that list. Interrogate counts `@overload` stubs, so document
them; Ruff's `D418` is ignored for `rust-build-release/src/utils.py` for that
reason. `tests/workflow_contracts/test_interrogate_gate.py` asserts the wiring.

### Skylos dead-code policy

Skylos scans action implementations, workflow helpers, root modules, and the
maintained tooling script (the roots in `[tool.df12_skylos]`), while excluding
test directories (`[tool.skylos] exclude`) so test-only imports cannot make
production symbols appear live. `$(SKYLOS)` runs the installed `df12-skylos`
command from df12-python-lints, pinned by `DF12_GATES_SHA`, under Python 3.14
because Skylos parses source using its own runtime AST; pinning that runtime
prevents phantom findings from newer Python syntax. The package's `skylos`
extra carries the one Skylos pin, and the command's behaviour and tests live in
df12-python-lints.

The typed `[[tool.skylos.dead_code.entrypoints]]` import rule in
`pyproject.toml` identifies the runner's conditional package and direct-script
imports. Its exact names cover `CargoContext`, `MutantsInvocation`,
`build_arguments`, `default_working_directory`, `prepare_cargo_command`,
`execute_cargo_command`, `acquire_inventory`, `render_outcome`,
`report_command`, `report_missing_command`, `report_preparation_failure`,
`report_rustflags_mode` and `create_app`. These boundaries capture context,
prepare and execute the injected command, acquire inventory, render events and
construct the registered CLI. Remove a selector when its verified runtime
boundary disappears.

Treat each finding as dead code until a runtime caller is verified. Remove
genuine dead code. For framework callbacks, protocol implementations, or other
implicit runtime callers, first add a narrowly typed `[tool.skylos.dead_code]`
entry-point rule with the full name and verified caller. Only when that
boundary cannot be modelled as an entry point, record a named exception with:

```shell
make skylos-allow SYMBOL=registered_handler REASON="Loaded by plugin registry"
```

Both values must contain non-whitespace text. `SYMBOL` avoids WSL's injected
hostname `NAME` environment variable. The target refuses wildcard symbols and
hands the values to `df12-skylos allow`. Do not add baselines, bulk exceptions,
or unreasoned allow-list entries. Remove an allow-list entry when its dynamic
boundary disappears; `df12-skylos prune` lists the entries that hide nothing.
The command holds the ignored `.pyproject.toml.df12.lock` through the complete
whitelist update, so concurrent verified exceptions cannot overwrite one
another. That lock uses `fcntl`, so record exceptions on Linux, macOS or WSL.
The command does not support native Windows.

The Makefile contract tests parse the Makefile with Makeutil. `make test`
requires Makeutil before executing the suite. Install the released parser by
downloading the `makeutil` 0.1.2 archive for your platform from
<https://github.com/leynos/makeutil/releases/tag/v0.1.2> and putting the binary
on `PATH`; makeutil is never built from source. The Linux coverage jobs install
the same version with the `install-makeutil` action. Makeutil publishes Linux
binaries only, so the macOS and Windows legs skip the parser-backed Makefile
contract tests, which are platform-independent and run on the Linux legs.

## `setup-uv` Pinning

Actions and workflows in this repository consume `astral-sh/setup-uv` by full
commit SHA rather than by mutable version tags. This follows the repository
security rule for third-party actions: callers should execute a reviewed Git
object, not whatever a tag happens to resolve to later.

Keep all `setup-uv` references on the same SHA unless there is a deliberate
compatibility reason to split them. A pin update is repository-wide
maintenance: search for `astral-sh/setup-uv@`, update every matching action or
workflow reference together, and run the normal action test gates before review.

The `macos-package` action passes `version: latest-known`, so it requires a
setup-uv revision that resolves that value from bundled checksum metadata. Its
current compatible pin is `c18668ad3cf93ea998bef934396af7bb5c839dc7`; this
avoids fetching Astral's mutable remote versions manifest during release
packaging. Keep the action's manifest test synchronized with both this SHA and
`latest-known`. The repository's `rust-toy-app.yml` workflow exercises the
actual action on macOS; local `act` tests cannot cover that path because macOS
packaging tools are not available in its Linux container runtime.

When changing the pin, include the target SHA in the change description and
verify affected act workflow tests where the action runs under `nektos/act`. If
act cannot execute the real `setup-uv` path on the local runner, document the
reason and keep the unit or manifest tests that assert the pinned reference in
sync with the new SHA.

## Node.js 24 action pins

Executable cache, artefact, and sccache action references must use immutable
full commit SHAs for revisions that support Node.js 24. The current contract
covers `actions/cache`, `actions/cache/restore`, and `actions/cache/save` at
`55cc8345863c7cc4c66a329aec7e433d2d1c52a9`, `actions/upload-artifact` at
`043fb46d1a93c77aae656e7c1c64a875d1fc6a0a`, and
`mozilla-actions/sccache-action` at `fc920bf0ec8de6ee65d409111f7ec508035751ba`.
Cache sub-action paths are checked independently, so each path must remain
listed when the approved revision map changes.

The repository-wide contract in
[`test_node24_action_pins.py`](../.github/actions/tests/test_node24_action_pins.py)
parses every `.yml` and `.yaml` file below `.github`, walks nested mappings
and lists, and checks each string-valued `uses` reference for the covered
actions. Update the revision map and this policy together when a supported
Node.js 24 revision changes; preserve the action's inputs and other manifest
values.

## Maintaining `setup-rust` Node.js Action Pins

The [`setup-rust` action manifest](../.github/actions/setup-rust/action.yml)
uses `actions/cache`, `mozilla-actions/sccache-action`, and
`msys2/setup-msys2`. Pin each action by a verified full commit SHA.

When updating these Node.js 24 action dependencies:

1. Inspect the upstream `action.yml` at the selected revision and verify that
   its `runs.using` value declares the required Node.js runtime.
2. Update every affected `setup-rust` manifest step together so all supported
   runner paths use the intended revisions.
3. Synchronize the exact revision strings in `NODE24_ACTION_REVISIONS` in the
   [`setup-rust` manifest tests](../.github/actions/setup-rust/tests/test_setup_rust_manifest.py).
4. Run the manifest tests and supported runner-backed workflow validation.

The static manifest assertions must remain in place: runner execution proves
that the action works, but cannot prove that a pin is the intended revision.

## The action pin inventory

A full commit SHA pin fixes a composite action's _own_ revision. It says
nothing about the `uses:` references nested inside that composite, and those
run too. GitHub can retire a release of a nested dependency — `actions/cache`
v4.1.2, `6849a6489940f00c2f30c0fb92c6274307ccb58a`, was retired this way — and
a job that reaches it then fails during **action preparation**, before its
first step runs, with no commit of the consumer's own in between. Every local
gate stays green, because nothing local resolves a pin's transitive set.

[`action_pins.py`](../action_pins.py) makes that set explicit and writes it to
[`.github/action-inventory.json`](../.github/action-inventory.json), which is
checked in so it travels with the revision it describes. A consumer holding
`<action>@<sha>` can read the inventory at that same `<sha>` and learn what the
pin reaches. The file has two sections, because two different questions are
asked of it:

`actions`: Keyed by action path. What that action reaches as this checkout
stands, following first-party references transitively. This is the consumer's
lookup: their pin resolves to a tree, and this is that tree.

`revisions`: Keyed by `<action>@<revision>`. What a specific revision _this
repository_ references reaches. This audits our own pins, and it covers
revisions that do not resolve in a normal clone: a branch head merged with a
squash stays out of reach of the default branch even though the commit is real.
Those are recorded as `unresolved` gaps rather than treated as passes. A gap
means "this checkout cannot say", which is not the same answer as "nothing
retired" — callers distinguish the two with
[`unknown_references`](../action_pins.py).

### Maintaining the inventory

The contract tests fail when the file disagrees with the checkout, so any
change to a manifest, a workflow, or a pin obliges a regeneration:

```bash
make action-inventory     # regenerate in place
make check-action-inventory   # fail if the checked-in file is stale
```

`make test` runs the contract tests, including the freshness check, so a
forgotten regeneration fails the pull request rather than landing quietly.

When GitHub retires another release, add it to `RETIRED_REVISIONS` in
`action_pins.py`. Each entry is a full `<action>@<sha>` reference with the
reason attached, so the reason travels with the exact object it condemns. The
contract tests then fail until the reference is gone from every manifest,
workflow, and inventory.

Two properties of the file are deliberate and should not be "fixed":

- **No timestamp and no `HEAD` revision.** The file ships inside the revision
  it describes. Recording that revision in the file would be self-referential:
  committing the file changes the value it stored, so the freshness check would
  fail forever after the first commit.
- **A shallow checkout refuses to build.** `build_inventory` raises rather
  than recording every unresolvable reference as a gap, because a shallow clone
  cannot read _arbitrary_ revisions and the result would describe the clone's
  depth rather than the repository. The rebuilding contract tests skip on a
  shallow checkout for the same reason. That skip is only honest while some job
  still checks out full history; `ci.yml`'s `coverage` job uses
  `fetch-depth: 0` and runs the same suite, and a test asserts that depth is
  present so the enforcement cannot disappear unnoticed.

## `setup-rust` and the rustc wrapper

`mozilla-actions/sccache-action` installs sccache and exports `SCCACHE_PATH`.
It does not export `RUSTC_WRAPPER`, and Cargo routes compilation through
sccache only when that variable names it. So `setup-rust` exports the wrapper
itself, in a step that must follow both sccache-action steps because
`SCCACHE_PATH` is their output.

The failure this fixes was silent, which is why it lasted: the action reported
sccache as enabled, the binary was installed, and every consumer that did not
set the wrapper itself compiled without it. Chutoro recorded zero compile
requests, and the cost only became visible once the `target` archive that had
been masking it was removed.

A job-wide wrapper reaches processes that cannot use it: a root lane run through
`sudo -E` (root's `rustc` against a server owned by the runner user) and
nested cargo builds such as trybuild fixtures. The `export-rustc-wrapper` input
(default `true`, so nothing changes) lets a job decline it: the export step
then reports `not-exported` and does not write `RUSTC_WRAPPER`; `SCCACHE_PATH`
stays as the sccache action exported it. The server start treats `not-exported`
like `exported`, so a scoped wrapper finds a running server, and it publishes
the `sccache-path` output only after a successful start: after a fallback the
output is empty, because wrapping with it would restart a dead server. The
input is read only after the caller-set check, so it can never override a
caller's wrapper, and only the exact value `true` exports (an explicitly empty
value opts out; the shell default is `${EXPORT_WRAPPER-true}`, which
distinguishes unset from empty).

Measured on pg-embed's trybuild `ui` binary with a local-disk store (1,547
compile requests, 1,265 executed), every executed compile was a miss, on a
second run as well, so the wrapper added only cost there: 252 s plain, 269 s
cold, 261 s on the second run. On a networked backend each of those misses also
pays a store round trip, which is the likely source of the several-fold
slowdown seen in CI (125 s to past 360 s); that part is inferred, not
reproduced.

A shim that falls through to plain `rustc` for root was considered and held
back: it would stop `RUSTC_WRAPPER` naming sccache, which breaks the caller-set
detection here and contracts in several consumers.
`test_rustc_wrapper_export.py` holds the input's default, the opt-out, the
published path and the precedence of a caller's value.

Rules to keep:

- A caller's existing `RUSTC_WRAPPER` wins, including a deliberate empty value,
  and the action says so in a notice. Someone wrapping rustc for their own
  reasons must not be overridden silently. The guard uses `${RUSTC_WRAPPER+x}`
  rather than `-v`, which needs Bash 4.2 that macOS runners do not have.
- A missing `SCCACHE_PATH` fails the step rather than skipping the export.
  Skipping would restore exactly the silent uncached build this exists to end.
- The wrapper is written to `GITHUB_ENV` **before** the counters are zeroed. A
  failure while zeroing costs a clean statistics baseline; writing second would
  cost the cache itself, so that path warns and keeps the wrapper.

Every terminal path reports one bounded
`metric setup-rust.sccache.wrapper=<state>` line over `exported`,
`not-exported`, `caller-set`, and `missing-sccache-path`. Keep the name fixed
and the values inside that set, with no path or wrapper value in the line.

The backend is chosen in a separate step **before** the sccache-action steps,
and that position is the whole point. sccache binds its backend once, when the
server starts, and the first thing here to start one is the `--zero-stats` in
the wrapper step that follows those sccache steps. `GITHUB_ENV` reaches only
the next step, so `SCCACHE_GHA_ENABLED` exported alongside the wrapper would be
read by nobody: the job would keep a local-disk cache while every log line
claimed the backend was selected. The two exports therefore sit on opposite
sides of the sccache steps, each for its own reason, and neither can move. A
manifest test holds both orderings.

The sccache-action steps do not start a server themselves. What they do is write
`ACTIONS_CACHE_SERVICE_V2=on` to `GITHUB_ENV`, forcing GitHub's v2 cache
service on every step after them. On a GitHub-hosted runner that is what a
caller wants. On Ubicloud it overrides the cleared value
`export-ubicloud-cache-credentials` published, and the proxy serves v1.

So the action records the caller's `ACTIONS_CACHE_SERVICE_V2` before those
steps and restores it after them, reporting
`metric setup-rust.sccache.cache-service=<restored|unchanged|absent>`. Rules to
keep:

- The record uses `${VAR+x}` and the heredoc delimiter form in `GITHUB_OUTPUT`.
  Clearing the variable, which is what the credentials action does, is a
  choice, and a `name=value` line cannot carry an empty value back.
- A caller who never set it gets `absent` and keeps the action's `on`.
  Restoring an absence would clear the variable and send sccache at a v1
  service GitHub no longer runs.
- Record and restore share one `if:` predicate. Gating one and not the other
  would strand a value.

Then a final `run:` step starts the server, reporting
`metric setup-rust.sccache.server=<started|started-stats-not-zeroed|start-failed|caller-set|missing-sccache-path>`.
It stops any server first, because sccache binds its backend at start and
never rebinds, so one started before the restore would hold exactly the
configuration being replaced. Zeroing the counters moved here from the wrapper
export, and is belt and braces: a server this step started has zero counters
already, but a `--start-server` that adopted one would not. A failure to zero
costs a baseline rather than the cache, so it warns.

The start is fail-open. Before it, the step writes a config file under
`RUNNER_TEMP` holding `server_startup_timeout_ms = 60000` and exports
`SCCACHE_CONF` to the server and to `GITHUB_ENV`, because sccache's 10 s
startup timeout is settable only through that file and the backend probe on
Ubicloud intermittently outlasts it. A caller's own config is kept, with the
key written first so it stays top level, and a root key the caller set wins,
bare or quoted (a key under a table header is not the root key). The scanner
that decides this reads the caller's file the way TOML does, because a line
scan alone would take string content for settings. It tracks multi-line basic
(`"""`) and literal (`'''`) strings, honouring an escaped quote inside a basic
one and a run of three to five quotes at a closing delimiter, so timeout-like
text inside a multi-line string does not count as a root key. A comment ends
the scan of its line, and a delimiter inside a comment or a one-line string
opens nothing, so mentioning `"""` in either does not swallow the caller's own
timeout. `test_sccache_config_scanner.py` holds each of those cases against
`tomllib`. The merged copy is created under `umask 077`, since a caller's
config may hold backend credentials. Which branch decided is reported as
`metric setup-rust.sccache.timeout=<caller|merged|default>` (the caller's own
timeout kept, the default prepended to their config, or the default alone). If
the server still will not start, the step warns, writes `RUSTC_WRAPPER=` to
`GITHUB_ENV` (an empty value counts as unset, so Cargo compiles with plain
rustc) and exits 0 with `start-failed`: a cache is an optimization and an
unreachable one must never fail a job.

A fallback must stay detectable, so it raises three signals and a contract
holds each:

- a warning annotation titled `sccache-fallback`, reading "sccache server did
  not start within 60 s; this job compiled without the compiler cache". The
  title is what estate-wide detectors count on recent runs, so it never changes;
- the line `sccache: FALLBACK (cache disabled for this job)` appended to
  `GITHUB_STEP_SUMMARY`, which shows on the run page and not only in the log;
- the `sccache-status` output, `fallback` here and `started` on success, empty
  when the action did not start the server, for a caller workflow to act on.

Whether the restart may happen is read from the wrapper step's `state` output,
not from `RUSTC_WRAPPER`: an inherited wrapper may name this very binary, and
stopping the server behind it would discard the statistics of everything
compiled so far in the job.

The manifest tests hold the whole chain: selection, record, sccache steps,
restore, wrapper export, start. `GITHUB_ENV` reaches only the next step, so no
two of these can be merged.

Without that variable sccache writes to local disk, which nothing persists, so
`RUSTC_WRAPPER` alone buys a wrapper and an empty cache.

The selection is runner-aware, as
[ADR 0005](adrs/adr-0005-runner-aware-sccache-backend.md) records. It is a
pinned `actions/github-script` step, because the runner hands
`ACTIONS_CACHE_URL` and `ACTIONS_RUNTIME_TOKEN` to action steps only, and the
URL is what tells the runners apart. `runner.environment` cannot: on a
fork-fallback job it varies with the event. The runner decides which service:

- a private address literal in `ACTIONS_CACHE_URL`, with a runtime token, is
  Ubicloud's proxy. The step masks both credentials before writing anything,
  exports them, clears `ACTIONS_CACHE_SERVICE_V2`, and selects `ubicloud`. An
  already-cleared `ACTIONS_CACHE_SERVICE_V2` means
  `export-ubicloud-cache-credentials` ran first, and nothing is exported twice;
- any other runner with a runtime token is GitHub-hosted. Left to the action,
  it selects `local`: the step exports `SCCACHE_DIR` as
  `${{ runner.temp }}/sccache` and the action caches that directory itself, as
  described below. GitHub's service is selected (`github`) only when the caller
  enables it with their own switch;
- nektos/act (`ACT` set), or no runtime token, has no usable service, and
  selects `local` rather than failing the build.

The caller decides whether sccache uses a service at all, and the tests hold
the order. An explicit `SCCACHE_GHA_ENABLED` or `SCCACHE_GHA_VERSION` wins,
`false` and empty included, read the way sccache 0.17 reads it (`true`, `on` or
`1`, in any case): someone who turned the cache off did so deliberately, and a
`SCCACHE_DIR` set alongside it does not override that. Failing an explicit
value, a caller-set `SCCACHE_DIR` means they mounted storage of their own, and
selects `local`, and the action caches nothing of it. Only when the caller
chose nothing does the step write anything itself: `SCCACHE_GHA_ENABLED=true`
on Ubicloud, `SCCACHE_DIR` on a GitHub-hosted runner.

The hosted arm owns its directory's cache in three steps between the selection
and the server start, all gated on the selection's `owns-local-cache` output.
That output is true only on a GitHub-hosted runner left to the action and under
`cache-provider: github`, because `external` hands every cache path to the
caller.

- "Key the sccache directory cache" builds one lane's key,
  `sccache-<OS>-<arch>-<compiler>-<discriminator>-<lockfile>-<run id>`, with
  restore keys that drop the run id and then the lockfile. The compiler is a
  `cksum` of `rustc -vV`. The discriminator is `sccache-cache-discriminator`,
  or the job id by default, with anything outside `[A-Za-z0-9._-]` replaced,
  since a cache key may not hold a comma.
- On a push to the default branch, the full `actions/cache` action restores
  the directory and its post-job step saves it under the run's key. A composite
  action has no post step, so this is the only way to save after the caller's
  build.
- Everywhere else, `actions/cache/restore` restores and never writes.

The two cache steps' predicates are exact complements, and a contract asserts
both whole. The trunk is the single writer: a pull request can read only its
own scope and the default branch's, so a save from one would warm nothing but
itself, and two writers would contend for the key. Both steps name one path,
key and restore-key set, and use the repository's single `actions/cache`
revision.

`expect-cache` (`ubicloud`, `github` or `any`, default `any`) fails the step
when the selection differs, before anything is exported. A job pinned to
Ubicloud with no fork fallback sets `ubicloud`, so a missing proxy stays a red
build rather than a silent fall to local disk.

The step reports the selection as the `cache-backend` output and as
`metric setup-rust.sccache.backend=<ubicloud|github|local>`, and names the
chooser (`action`, `caller-switch` or `caller-directory`) in its notice. Keep
the metric name fixed and its values inside that set, with no URL, path or
token in either line.

The private-address check is a copy of the one in
`export-ubicloud-cache-credentials`, because a composite action cannot share a
JavaScript module without reaching outside its own directory.
`test_sccache_backend_properties.py` holds the two copies identical, character
for character, and drives both decisions over the same hosts. Change them
together.

`.github/workflows/test-setup-rust-sccache.yml` proves the part the unit tests
cannot, on a real GitHub-hosted runner. It asserts the selection is `local`,
that a cacheable compilation reached the backend without error, and that the
cache location reads `Local disk`, which on this arm is the action-owned
`${{ runner.temp }}/sccache`. Assert the location as well as the requests: the
request count alone once passed while the cache was not where the log claimed.
The lane also runs on pushes to main, so the trunk saves the directory, and
whenever a directory was restored it requires the toy app's build to record a
hit. Further jobs assert a caller's wrapper and a caller's
`SCCACHE_GHA_ENABLED=false` both survive, and that `expect-cache: ubicloud`
fails there. The `ghac` location is asserted on Ubicloud, by
`test-ubicloud-sccache-proxy.yml`.

On Ubicloud, `setup-rust` needs no credentials step of its own any more. A job
that does call `export-ubicloud-cache-credentials` must still call it **before**
`setup-rust`: the GitHub Actions backend reads its endpoint when the sccache
server starts, so credentials published afterwards arrive too late.

## `sccache-report` and the fallback-statistics trap

Since `setup-rust` fails open (a server that will not start falls back to an
uncached build and reports `sccache-status` `fallback`), any step that reads
sccache's statistics after the build must stand down on a fallback: the dead
server has none, and with no server `sccache --show-stats` prints empty default
statistics instead of starting one (`sccache --zero-stats` is the command that
starts a server), so an unguarded report publishes a table of zeros for a job
that never used the cache. whitaker, netsuke and podbot each carry the same
guard added by hand.

The `sccache-report` action owns it once. It cannot be part of `setup-rust`,
whose work ends before the build and which, as a composite action, has no post
step; and a shim replacing `sccache --show-stats` was rejected because it
changes a binary callers also run directly. A consumer calls the action after
the build under `if: always()`, passing `status` and `backend` from
`setup-rust`'s outputs, and conditions its health check on the `reported`
output. `test_sccache_report.py` runs the shipped script against a stub
sccache: a fallback never invokes sccache, reports `false` and writes nothing;
any other status writes text and JSON and the summary; a missing binary stands
down instead of failing. Seven mutations each fail a named case.

## `ci-telemetry-start` and `ci-telemetry-finish`

The pair measures a job's CPU, memory and disk and prints one record. The
decision and its reasons are in
[ADR 0008](adrs/adr-0008-ci-telemetry-start-and-finish.md); this section is the
contract a maintainer needs.

This repository runs the pair from its local paths in the `python-tests` and
`coverage` jobs of `ci.yml`, so that their runner size can be judged from
measured load.

### State files

Both actions use `$RUNNER_TEMP/ci-telemetry/` (falling back to `/tmp`):

- `meta.json`, written by start: `format`, `sampler`, `nproc` (the processors
  the process may use), `clk_tck`, `interval_seconds`, `disk_path`,
  `started_ns` and `runner_os`.
- `samples.tsv`, appended by the sampler and by finish's own final sample. One
  line per sample, tab-separated, in the order of `SAMPLE_COLUMNS`: monotonic
  nanoseconds, the ten aggregate `cpu` counters of `/proc/stat` (user, nice,
  system, idle, iowait, irq, softirq, steal, guest, guest_nice), `MemTotal`,
  `MemAvailable` and free disk in KiB.
- `sampler.pid` and `record.json`.

Start clears all four before it writes. The reader skips a line that is
truncated, has the wrong number of columns, is not numeric, or whose timestamp
does not advance, so a sampler killed mid-write never corrupts the record.

### Sampler lifecycle

Start detaches `sampler.py run` with `start_new_session=True`, so it survives
the step. Finish stops it by PID, SIGTERM first and SIGKILL after 15 s, after
checking that `/proc/<pid>/cmdline` still names `sampler.py` (a recycled PID is
not signalled). The runner's orphan-process cleanup runs after a job's steps,
so the sampler may already be gone; finish then takes its own final sample and
builds the record from the file. `stop_sampler` reports `stopped`,
`already-exited`, `killed`, `no-pid` or `inspection-failed`.

### Reducing samples

`summarize.py` is pure. `Sample.busy` excludes steal and does not add guest;
`Sample.total` adds idle, iowait and steal. Each consecutive pair gives an
interval; an interval whose total did not advance, or whose busy time went
backwards, is skipped. Busy cores per interval are utilization times `nproc`;
the average is time-weighted over all intervals, p95 is nearest-rank, and
saturation is the fraction of intervals above 0.90 utilization (strictly).
Core-seconds are busy jiffies over `CLK_TCK`; efficiency divides them by the
counted intervals' wall time times `nproc`.

### Platform and degraded states

`sampler.classify` returns `proc-stat`, `unsupported-os` (not Linux),
`container` (`/.dockerenv`, or a container runtime in the init cgroup) or
`unknown-environment` (the probe could not read its files). Only `proc-stat`
reports CPU and memory; `container` and `unknown-environment` keep disk. Finish
adds `not-started`, `state-invalid` and `error`. Each exists so a degraded job
is visible in the record rather than shaped like a healthy one.

### sccache statistics

`sccache_stats.py` normalizes `sccache --show-stats --stats-format=json`. It
reads only fields present unrenamed from 0.12 to 0.18: the integer statistics
under `stats`, the per-language `cache_hits` and `cache_misses` maps (summed
over `counts`), `version` and `cache_location`. Missing or wrongly typed fields
raise `StatsError` and give `sccache_stats_source: unreadable`, since a shape
change must surface rather than become a healthy-looking zero.

The module keeps three layers apart. `normalize` and `decide_status` are pure.
`read_stats_file`, `run_stats` and `server_reachable` touch the machine and
return what happened (an `Outcome` of `ok`, `absent`, `unreadable`, `invalid`,
`failed` or `timeout`, or a bool) instead of hiding failure as `None`; the
socket probe is a loopback connection only, on `SCCACHE_SERVER_UDS` when set,
else the TCP port in `SCCACHE_SERVER_PORT` (default 4226). `collect`
orchestrates them over the injected `Probes`.

The status decides whether counts exist. `started` and `fallback` come from
`setup-rust`'s `sccache-status` when given, and nothing is probed then.
Otherwise `gather_facts` asks for the binary and the server and `decide_status`
returns `absent` (no binary), `started` (a server listening) or `fallback`.
`RUSTC_WRAPPER` is not consulted, since sccache also serves C and C++ compilers
as a launcher. Only `started` reads statistics: the `sccache-report` file, and
sccache itself once, only when that file is absent. A file that exists but is
unreadable or invalid is reported through `sccache_stats_problem`, not replaced
by a rerun. `--show-stats` with no server prints empty defaults, so a fallback
job carries null counts.

The fixtures under `tests/fixtures/sccache/` are real output: probe-crate
captures from the 0.12.0, 0.16.0, 0.17.0 and 0.18.0 release binaries, the
0.17.0 output with no server, and two captures from whitaker's coverage jobs on
GitHub's cache. `requests_not_cacheable` is recorded beside
`non_cacheable_compilations` because the latter stayed 0 where 15 requests were
not cacheable.

### Runtime requirements

Standard-library Python 3.10 or later (`python3`, else `python`); no `uv`, no
packages. Without Python each action warns and exits 0. Every script exits 0
whatever happens.

### Test-phase figures and thresholds

The policy lives in `scripts/test_phase.py` and takes values only: normalized
counters, a `Thresholds` and a `JobContext`. Everything that touches the
outside world sits in the adapter `scripts/threshold_settings.py` and in
`finish.finish`/`print_marker`, so the policy is tested with constructed values.

- **Snapshot.** A second `sccache-report` call after the build writes the file
  named by `sccache-build-stats-file` (default `sccache-stats-build.json`,
  environment `CT_SCCACHE_BUILD_STATS_FILE`). `finish` reads it with
  `sccache_stats.read_stats_file`; `threshold_settings.snapshot_from_outcome`
  turns the outcome into a policy `Snapshot`: None for no file, a problem name
  (`snapshot-unreadable`, `snapshot-invalid`, `snapshot-shape`) or the
  normalized counters. `test_phase.collect` subtracts them from the final
  figures; a counter that went down is `counter-reset`.
- **Inputs and defaults.** Each action input maps to one environment variable
  that the adapter parses into `Thresholds`:

  | Input                       | Variable                       | Default     |
  | --------------------------- | ------------------------------ | ----------- |
  | `test-hit-ratio-min`        | `CT_TEST_HIT_RATIO_MIN`        | `0.80`      |
  | `test-min-compile-requests` | `CT_TEST_MIN_COMPILE_REQUESTS` | `20`        |
  | `min-free-disk-mib`         | `CT_MIN_FREE_DISK_MIB`         | `3072`      |
  | `thresholds`                | `CT_THRESHOLDS_MODE`           | `main-push` |

  A non-numeric or non-finite number falls back to its default. The job facts
  (`GITHUB_EVENT_NAME`, `GITHUB_REF` and `CT_DEFAULT_BRANCH`, from the event
  payload) become a `JobContext`.
- **Applicability.** `main-push` judges only a push to the repository's default
  branch (warm by construction); `always` judges every run; `never` judges
  none. Any other value judges nothing and adds one configuration message.
- **Nullability.** Schema 1 and the existing fields do not change. The six new
  fields are always present. `sccache_test_hits`, `_misses`,
  `_compile_requests` and `_hit_ratio` are null without a snapshot, a started
  server or counters that did not reset, and `_hit_ratio` is also null for a
  phase with no attempts. `sccache_test_problem` is null unless a snapshot
  exists but cannot be used (or the counters reset). `threshold_breaches` is
  null only when the thresholds do not apply; when they do it is `none` or the
  breached names even with no snapshot, because the free-disk threshold needs
  none. The grafana reader validates only its named fields, so additions are
  invisible to it.
- **Judgement.** The hit ratio is judged on the exact quotient of hits over
  attempts, not the rounded field, and only when the phase made at least the
  minimum number of compile requests. A breach is a message from
  `test_phase.messages`; `finish` prints each as a `::warning::` command through
  `threshold_settings.commands`. Nothing here ever fails the job.
- **Env.** `print_marker` and `emit` take the environment explicitly, so the
  breach decision and the warning text read the same mapping.

The tests (`tests/test_ci_telemetry_test_phase.py`) pin the manifest mapping
for every input, run `finish.main` end to end for a disk breach and for both
breaches, check `collect` with constructed snapshots and the adapter's reading
of each failure, drive custom floors and minimums through `F.finish`, snapshot
the breach states and warning text with Syrupy, and check `delta` with
Hypothesis. Update the snapshots deliberately (`--snapshot-update`) when
message text changes, and keep the pilot workflow's deliberately low thresholds
out of any merged workflow.

### Telemetry tests

The summarize tests run recorded sample files (`tests/fixtures/*.tsv`) and
compare to figures worked by hand in comments. The contract tests hold the
marker out of every echoed command and script, require the README example to
run finish last under `if: always()`, and keep secrets out of both manifests.
The end-to-end test runs the real start and finish scripts on Linux. Changes to
the formula are proved by mutation: a steal-counted-as-busy, guest-added,
p95-as-max and `>=`-for-`>` mutation each fail a named fixture.

### Calibration workflow

`.github/workflows/calibrate-ci-telemetry.yml` is dispatch-only. It runs each of
`ubicloud-standard-2`, `-4`, `-8` and `ubuntu-latest` twice, holding one
processor and then all of them busy for 60 s
(`.github/scripts/ci_telemetry_load.py`), and prints each record and a gate G3
verdict as notice annotations (`.github/scripts/ci_telemetry_verdict.py`). Read
the annotations from the check-run annotations API. The placement contracts
know the job through `CALIBRATION_JOBS` and `UBICLOUD_CALIBRATION_LABELS` in
`tests/workflows/_workflow_policy.py`: it must name exactly those four shapes,
and its workflow must be dispatch-only.

### Calibration results and the G3 verdict

Two dispatches on 2026-10-17 (runs 39046677003 and 39047223210), each with one
60 s burn per shape and load, sampled every 5 s (13 intervals). Busy cores are
the average with steal excluded; steal is the fraction of all CPU time.

| Shape                            | Load   | nproc | Run 1 busy | Run 1 steal | Run 2 busy | Run 2 steal |
| -------------------------------- | ------ | ----: | ---------: | ----------: | ---------: | ----------: |
| `ubicloud-standard-2`            | 1 core | 2     | 1.018      | 0.004       | 1.030      | 0.001       |
| `ubicloud-standard-2`            | all    | 2     | 1.535      | 0.228       | 1.987      | 0.002       |
| `ubicloud-standard-4`            | 1 core | 4     | 0.934      | 0.027       | 0.897      | 0.034       |
| `ubicloud-standard-4`            | all    | 4     | 3.896      | 0.022       | 3.926      | 0.014       |
| `ubicloud-standard-8`            | 1 core | 8     | 1.016      | 0.003       | 1.029      | 0.003       |
| `ubicloud-standard-8`            | all    | 8     | 6.067      | 0.235       | 6.595      | 0.170       |
| `ubuntu-latest` (public, 4 vCPU) | 1 core | 4     | 1.016      | 0.000       | 1.030      | 0.000       |
| `ubuntu-latest` (public, 4 vCPU) | all    | 4     | 3.974      | 0.000       | 3.986      | 0.000       |

What it shows:

- `nproc` equalled the runner label's vCPU count on every leg of every shape.
- Where steal was low, busy cores read k within 0.2 (the one near-miss,
  `ubicloud-standard-4` at k = 1 in run 2, read 0.897, a 10.3% deviation with
  3.4% steal).
- Steal above 5% occurred on the full-load leg only: `ubicloud-standard-2` in
  one of two runs, `ubicloud-standard-8` in both runs, and never on
  `ubicloud-standard-4` or `ubuntu-latest`. On those legs busy plus steal was
  99.3% to 99.6% of CPU time, so the arithmetic is consistent: the VM was
  denied part of the CPU it asked for. Steal is an observed property of the
  host at that moment, not an error in the measurement. It recurred on
  standard-8 and appeared on standard-2 in one run only, so these two runs do
  not show that it belongs to a shape; read it as host contention, which the
  record reports as `cpu_steal_fraction`.

Gate G3 is decided "Revise": efficiency is computed against `nproc`, the label
is kept for cost, and steal is reported separately and never counted as busy.
The formula needs no correction.

## The toy app's nested cargo build

`rust-toy-app/tests/manpage_generation.rs` runs `cargo build --frozen`: the
crate commits its `Cargo.lock`, and the build must not resolve or fetch while
it holds the package-cache lock, so the dependencies have to be in the cache
already. `.config/nextest.toml` bounds that test with a serial
`nested-cargo-builds` group, a 60-second slow-timeout terminating after ten
periods, and a 30-minute global timeout. A setup script, `warm-manpage-build`,
runs the same build once before the test starts, with no kill timer of its own:
on a saturated host the wait for a compile slot can outlast any fixed
allowance, and a timer on it cancels the run with no test executed, so the
global timeout is its only bound. No workflow runs nextest today
(`use-cargo-nextest: 'false'`); the file records the bound for anyone who does,
via `--config-file ../.config/nextest.toml` from the crate directory.

## `setup-rust` and the mold linker

`install-mold` installs a pinned mold release on Linux runners so that the
estate's build standard can enable mold with one input rather than an `apt`
step in every workflow. The step runs
`.github/actions/setup-rust/scripts/install_mold.py`, which owns every
decision; the step only binds the runner's values through `env`.

Why this is not an `install-tool` manifest entry: `install-tool` installs one
binary member from an archive. mold is a tree, and a compiler driver asked for
`-fuse-ld=mold` looks for `ld.mold`, which the archive ships as a symbolic link
beside `mold`, with `libexec/mold/ld` and `lib/mold/mold-wrapper.so` for the
other ways of invoking it. Extending `install-tool` to trees would change its
contract for every tool it serves, so setup-rust holds its own digest table,
`MOLD_DIGESTS`, in the script.

sccache is the one tool pinned at two versions. 0.12.0 sits beside 0.17.0 for
consumers that pin it, and the resolver selects by exact version, so neither
shadows the other. 0.12.0's assets were read, not inferred: Windows x86_64
ships a zip and a tarball (the zip is pinned), Windows ARM64 ships a tarball
only, and 0.17.0 deliberately has no Windows ARM64 row. To bump a tool, add a
new entry rather than editing the old one, download every archive, compare
against the sidecar and stop on disagreement, then extend the real-install
matrix in `test-install-tool.yml`.

Rules to keep:

- **The pinned digest is the trust anchor, computed from an independent
  download.** 2.41.0's digests were computed from fresh downloads and agree
  with the digests GitHub records for the release assets and with netsuke's
  `tools/mold/SHA256SUMS`. A new version needs both architectures recorded
  before a caller can ask for it, and the action's `mold-version` default must
  be one of them; a contract holds that.
- **Fail closed, with one category.** An unlisted version or architecture, a
  failed or truncated download, a digest mismatch, an archive without
  `bin/mold` and `bin/ld.mold` or with anything beside its single top-level
  directory, a member that would land outside the staging directory, a binary
  reporting another version, and any filesystem or runner-file error all fail
  the job. Each is a `MoldInstallError` subclass naming one bounded category,
  `main` prints exactly one `failed` metric and one
  `metric setup-rust.mold.failure=<category>`, and none of them leaves a
  completion marker or a `PATH` entry. `http.client.IncompleteRead` is not an
  `OSError`, so the download catches `HTTPException` too.
- **The tool-cache path carries the digest.**
  `<tool cache>/mold/<version>-<digest>/<arch>` with an `<arch>.complete`
  marker beside it. A changed pin for the same version therefore never reuses a
  tree unpacked from the old archive. A marked tree is a `hit` only while every
  required file is present and the binary under it still reports the pinned
  version; otherwise it is `stale` and reinstalled. The state is reported as
  `metric setup-rust.mold.cache=<miss|hit|stale>`, beside an elapsed-time
  bucket.
- **Side effects sit behind two adapters.** `scripts/mold_adapters.py` holds
  `run_binary` and `open_url`, the only places the installer touches a process
  or the network. `install` and `main` take them as parameters, so tests
  substitute stand-ins, and `probe` returns a typed `Probe` that keeps a
  failure's kind instead of collapsing it into "not installed".
- **The unpacked tree is renamed into place.** It is unpacked beside its
  destination, so the rename stays on one filesystem and a reader never sees
  half a tree.
- **No linker flag.** Selecting mold is the consumer's `.cargo/config.toml`
  (concordat BD-002). A contract refuses `fuse-ld` and `*_LINKER` in every step
  of the action.
- **Off Linux it is a notice.** A matrix passes `install-mold` to every leg,
  so macOS and Windows report `skipped` and never fail.

`tests/test_install_mold.py` drives the script against stand-in archives served
from a `file://` base URL, `tests/test_install_mold_boundaries.py` substitutes
the adapters and makes the tool cache and runner files unwritable,
`tests/test_install_mold_properties.py` generates escaping member names and
link targets, and `tests/test_mold_contract.py` holds the manifest's guards,
command, outputs, default and input validation. All were proved by mutation.
The installer and its assertion script declare Python 3.12, an inline-recorded
exception to the scripting standard's 3.13: they run on Ubuntu 24.04, whose
system interpreter is 3.12, and a 3.13 floor would download an interpreter on
every job. `.github/workflows/test-setup-rust-mold.yml` runs the action on
x86_64 and aarch64 Linux (a fresh install, a cached second call, a build linked
by mold and a tampered archive refused) and on macOS and Windows (the skip),
with every assertion in `.github/scripts/assert_mold_install.py`.

## `setup-rust` and clang and lld

`install-clang-lld` installs clang and lld on Linux runners so that a build
whose linker is `clang` with `-fuse-ld=lld` (the coverage lanes, where lld is
needed for `llvm-tools` compatibility) does not need an `apt` step in every
workflow. It is a plain inline step in
[`action.yml`](../.github/actions/setup-rust/action.yml), unlike mold: both
packages come from the runner's own Ubuntu archive, so there is no download or
digest to pin.

Rules to keep:

- **Opt-in and validated.** The default is `false`, and a value other than
  `true` or `false` fails the job rather than silently skipping the install.
- **Linux installs, everything else skips.** On Linux the step runs
  `sudo apt-get update` and then
  `sudo env DEBIAN_FRONTEND=noninteractive apt-get install --yes
  --no-install-recommends clang lld`.
  A failed `apt-get` call fails the step. On macOS and Windows a notice is
  printed and nothing is installed, so a matrix can pass the input to every leg.
- **PATH verification.** After the install, the step checks that both `clang`
  and `ld.lld` resolve on `PATH` and fails with one
  `::error title=setup-rust clang-lld::` annotation naming every missing tool.
- **A closed failure vocabulary.** Every failure prints one annotation naming
  the operation and one `metric setup-rust.clang-lld.failure=<category>`, where
  the category is `apt-update`, `apt-install` or `missing-tool`. The step never
  reports `installed` after a failure.
- **One status, bounded metrics.** `clang-lld-status` is `installed` or
  `skipped`, and empty when the input is not `true`. The step prints
  `metric setup-rust.clang-lld=installed` or `=skipped` beside it. No path or
  package output reaches a metric. The step reports no elapsed time: it would
  need a clock boundary, and the job log already times the step.
- **No linker flag.** Selecting clang and lld is the consumer's Cargo
  configuration, or `CARGO_TARGET_<triple>_LINKER` and `RUSTFLAGS`, the same
  boundary as `install-mold`.

`tests/test_clang_lld_contract.py` holds the guards, outputs, default and input
validation, and runs both arms' shell fragments against a stubbed `sudo`: the
order of the `apt-get` calls, a failure of either call with its category, each
tool missing alone and together, the whole metric vocabulary, and the off-Linux
skip's output file. `.github/workflows/test-setup-rust-clang-lld.yml` runs the
real action on Linux (the install, both tools on `PATH`, and a toy app linked
by lld) and on macOS and Windows (the skip).

That workflow sets the top-level concurrency group
`${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}`
with `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`. The
lane holds Linux, macOS and Windows runners to install tools and link a toy
application, so a newer push to the same pull request cancels the superseded
run instead of letting it finish for no benefit; runs for other events and
other workflows are untouched.

## Rust action cache ownership

The [`setup-rust`](../.github/actions/setup-rust/action.yml) and
[`generate-coverage`](../.github/actions/generate-coverage/action.yml)
manifests share a `cache-provider` boundary. `github` is the
backward-compatible default: the actions own their Cargo archive caches, while
setup-uv retains its automatic GitHub-hosted versus self-hosted policy.
`external` disables those Cargo and uv archive caches so the caller can mount
the same paths through exactly one other provider. Consumers on Ubicloud, or on
any other caller-owned cache setup, continue to use `cache-provider: external`.
The coverage action deliberately leaves ratchet-baseline paths under their
separate GitHub cache because external mode does not mount them.

### Interpreter-bound uv script environments

The shared uv cache also contains `environments-v2` virtual environments for
script runs. Those environments are bound to the exact Python interpreter that
created them, so do not reuse them across runners with different Python patch
versions. Cache-writing `setup-uv` steps in uv-consuming lanes set
`prune-cache: true`; this moves the key lineage and prunes before saving. Since
that input governs cache saving, a composite action that consumes a cache
restored earlier by its caller also runs
[`prune_uv_cache.sh`](../.github/scripts/prune_uv_cache.sh) after setup-uv and
before its first uv command. Direct workflow lanes use the same script. It
emits one bounded `uv-cache-prune.outcome=success|failure` metric to the job
log and summary; a prune failure keeps uv's exit status. The script retries
only the transient `Text file busy` case, which appears when setup-uv's
toolcache copy is still settling: `PRUNE_UV_ATTEMPTS` (default 3) and
`PRUNE_UV_RETRY_DELAY` (default 2) bound the retries, any other uv failure
returns immediately, and an exhausted budget exits with uv's real status. The
repository contract and the script's success and failure behaviour are covered
by [`test_uv_cache_prune.py`](../tests/workflows/test_uv_cache_prune.py), and
[`test_prune_uv_cache_script.py`](../workflow_scripts/tests/test_prune_uv_cache_script.py)
covers the retry, the immediate failure, the exhausted budget and a uv exit 75
that is not a retry signal. See
[ADR 0009](adrs/adr-0009-prune-uv-script-environments.md) for the cache policy
and its dated retry addendum.

The compiler cache is a separate boundary. `cache-provider` governs the Cargo
and uv archives only; which service sccache writes to is selected by runner, as
[ADR 0005](adrs/adr-0005-runner-aware-sccache-backend.md)
records and "`setup-rust` and the rustc wrapper" above describes. Neither input
changes the other, so an Ubicloud job with `cache-provider: external` still
gets Ubicloud's proxy for sccache. Caches do not cross between that proxy and
the hosted arm's `actions/cache` entries, and nothing here tries to bridge the
two. A fork-fallback job runs on Ubicloud on the default branch, so it saves
nothing to the hosted arm's cache, and its fork arm starts cold.

Those baseline steps use the `actions/cache/restore` and `actions/cache/save`
sub-actions rather than the full `actions/cache` action. The full action
registers a post-job save on its own primary key, so pairing it with an
explicit save step gave the same run-id-suffixed key two writers, and the
reservation lost the race on every run. Keep both halves on one pinned
revision; the manifest test in
[`test_ratchet_baseline.py`](../.github/actions/generate-coverage/tests/test_ratchet_baseline.py)
enforces both properties. A Hypothesis property in the same file singles the
pairing out among every combination of the three cache action variants: the
earlier step must read and not write, and the later step must write and not
read. Any other pairing either gives the run-id key two writers or restores the
baseline again after the ratchet has advanced it.

Every action in this repository reaches `actions/cache`, and its `restore` and
`save` sub-actions, through one pinned commit. A moving tag such as `@v4` can
resolve to a release a transparent runner cache does not intercept, so its
saves become wasted upload. The contract in
[`test_cache_action_pinning.py`](../.github/actions/tests/test_cache_action_pinning.py)
sweeps every manifest under `.github/actions`, requires each reference to be a
full commit SHA, and requires all of them to share one revision, so bumping the
cache action stays a single decision rather than a per-action drift.

Two actions persist a ratchet baseline, `generate-coverage` and
`ratchet-coverage`, and both must use the same cache shape. The contract in
[`test_ratchet_baseline_cache.py`](../.github/actions/tests/test_ratchet_baseline_cache.py)
is parametrized over both: the restore/save split, one pinned revision per
pair, a run-scoped key shared by both halves, the prefix restore-key that
recovers the newest entry, restore before save over identical paths, and no
`cache-hit` guard on the save. Each action's own test directory keeps only what
is specific to it.

`generate-coverage` measures Python on an interpreter it chooses explicitly,
because a bare `uv venv` takes whatever interpreter uv discovers first and that
changed between uv releases. From uv 0.12.19 a pull request could measure on
3.14 while `main`'s baseline had been measured on 3.13, and every pull request
then failed the ratchet with no code change. Three mechanisms close it, each
contracted and proved by mutation:

- `Setup uv` installs an exact uv release (`version:`), so a uv release no
  longer changes what a run discovers. Dependabot does not bump that value;
  change it deliberately.
- `Resolve coverage interpreter` (`scripts/resolve_python.py`) runs after
  detection and before the baseline is restored, for Python and mixed runs. It
  takes the `python-version` input, then `UV_PYTHON` when the caller already
  pins it, then the first entry of `.python-version`, then the `python3` on
  `PATH` that `actions/setup-python` installed, which the step captures before
  `uv run` can put its own interpreter first. It fails the step rather than
  fall back on uv's discovery. uv locates the interpreter, installing it only
  when it is missing, and `run_python.py` builds `.venv-coverage` with
  `uv venv --python <path>`.
- The ratchet baseline key carries the interpreter's `major.minor`, as
  `ratchet-baseline-<os>-py<major.minor>-<run_id>`, restored by the prefix
  `ratchet-baseline-<os>-py<major.minor>-`. The segment is empty for a
  Rust-only run. A change of interpreter therefore restores nothing and starts
  a fresh baseline instead of failing every pull request against a figure
  measured on another Python, even where the first two mechanisms are bypassed.
  In a mixed repository the Rust baseline shares that entry and restarts with
  it.

[`test_coverage_interpreter.py`](../.github/actions/generate-coverage/tests/test_coverage_interpreter.py)
holds the manifest wiring and the venv arguments,
[`test_resolve_python.py`](../.github/actions/generate-coverage/tests/test_resolve_python.py)
the resolution order and version reading, and the cross-action cache contract
the key shape.

The Python dependency cache follows the same rule. `Cache Python deps` keys on
runner OS, architecture, `runner.environment` and the resolved `major.minor`,
repeats that prefix in its only restore key, and excludes
`~/.cache/uv/environments-v2` from the cached path while keeping `~/.cache/uv`.
Warm runs once failed `uv venv --python <that interpreter>` with exit 2 while a
cold run passed, with the cause hidden (issue #547). A restored script
environment built on another runner type or Python is the suspected cause, not
a confirmed one, so the exclusion removes that state rather than explaining it;
the next warm run on the affected lanes is the end-to-end evidence.
`run_python.py` also echoes uv's stderr when `uv venv` fails, as it already did
for `uv sync`.
[`test_generate_coverage_python_cache.py`](../tests/workflows/test_generate_coverage_python_cache.py)
asserts the exclusion, the retained positive path, and that the key and every
restore key carry each boundary; the venv failure's stderr is asserted in
`test_run_python_integration_uv_failure_modes`. Each was proved by mutation in
both directions, including a restore key shortened to the old prefix.

A separate reporting step emits bounded outcomes for both halves, because the
save runs long after the archive-cache reporter. Keep the restore states closed
to `hit`, `miss`, `skipped`, `disabled`, and `error`, and the save states to
`saved`, `skipped`, `disabled`, and `error`. Keep `skipped` distinct from
`disabled`: the steps carry an implicit `success()`, so an earlier failure
skips them while the cache is still configured, and conflating the two would
report a live cache as switched off. The notice must never carry the key, which
embeds the run id, nor the baseline paths.

The same states are emitted as two fixed metric lines,
`metric ratchet-cache.restore=<state>` and `metric ratchet-cache.save=<state>`,
for consumers that scrape rather than read. Keep the metric names fixed and the
values drawn from those vocabularies: a name or value that varied with the run
would give the series unbounded cardinality and make it useless to aggregate. A
test enumerates every step-outcome combination and asserts the emitted values
stay inside both sets, so widening a vocabulary in the manifest without
widening it there fails.

Those archive caches cover the Cargo registry and Git index only, plus the
installed Cargo binaries in the coverage action. Neither action archives the
`target` tree, and sccache owns compiler output in both. Repositories across
this estate build in two shapes: a debug or dev-fast tree built with Cranelift
and linked with mold for lint and test, and an instrumented
`target/llvm-cov-target` tree for coverage. A `target` archive captures one
shape, is invalidated on almost every change, and overlaps with sccache; the
rstest-bdd pilot measured 3.65 GB moved in about 121 s for one such archive.
sccache instead holds both shapes in a single store keyed by compiler flags.
Whitaker run 33744418209 (coverage under `-C instrument-coverage`) and Cuprum
run 33677926269 (Cranelift-built Whitaker lints) each report
`Non-cacheable compilations 0`, which is the evidence that the two shapes
coexist without conflict.

Size `SCCACHE_CACHE_SIZE` for both shapes. sccache defaults to a 10 GiB store.
Under the GitHub Actions backend (`SCCACHE_GHA_ENABLED=true`) GitHub's own
per-repository limit applies instead, so neither manifest exposes a sizing
input nor exports the variable. Callers that self-manage a local sccache
directory raise `SCCACHE_CACHE_SIZE` above the default so one store holds both
shapes.

Coverage keeps the LLVM codegen backend. Cranelift has no
`-C instrument-coverage` equivalent and cannot emit coverage instrumentation,
so an instrumented build must use LLVM. mold remains usable as the linker for
those builds.

[ADR 0003](adrs/adr-0003-sccache-owns-rust-compiler-output.md) records this
decision for both actions, including the measurements behind it and the
consequence of a cold sccache store.

Do not couple this input to `use-sccache`. The setup action's compiler-cache
backend is independent of its Cargo and uv archive caches. A caller mounting
`~/.cache/sccache` must disable the shared sccache action, install a trusted
prebuilt binary, set `RUSTC_WRAPPER=sccache`, and report the external volume's
cache result itself.

`rust-build-release` owns no caches itself. It declares the same
`cache-provider` and `use-sccache` inputs, validates the provider with the same
guard, and forwards both verbatim to its pinned nested `setup-rust` step, so a
caller three layers up can still name the cache owner. Its pin must therefore
stay on a revision that declares both inputs; the contract test in
[`test_setup_rust_reference.py`](../.github/actions/rust-build-release/tests/test_setup_rust_reference.py)
holds the expected SHA, the referenced revision's input surface, and the
forwarding together, so a bump that drops either input fails there.

Both actions validate the provider before cache use and report bounded provider
and archive-cache outcomes. Keep the allowed states closed to `hit`, `miss`,
`disabled`, and `error`; never include cache keys, paths, tokens, or raw errors
in the notice. The property tests in the setup-rust and generate-coverage test
directories prove that only the two exact provider names are accepted. Their
reporter tests exercise success, disabled, and failure observations. The
cross-action contract test in
[`.github/actions/tests/test_no_target_cache.py`](../.github/actions/tests/test_no_target_cache.py)
fails if a `target` path reappears in either manifest's cache inputs. When
this boundary changes, update both manifests, their action READMEs and
changelogs, the users' guide, that contract test, and these tests together.

## `install-tool` and the tool manifest

The manifest is `.github/tool-manifest.toml`, one entry per tool, version and
target triple. It is TOML rather than JSON because this repository already
parses TOML with stdlib `tomllib` in four places, and because these entries
need comments: where each digest came from, and whether an upstream sidecar
corroborated it. A provenance note kept anywhere but beside the digest it
describes will drift away from it.

Three fields exist for reasons that are not obvious from the data.

`url` is recorded rather than derived from the triple. Asset naming does not
follow it: sccache ships musl archives for every Linux target, and
cargo-nextest ships one `universal-apple-darwin` archive serving both Apple
targets. Deriving URLs would need an exception table longer than the data.

`member` is where the binary sits inside the archive. cargo-nextest and
cargo-llvm-cov put it at the root; cargo-audit, cargo-dylint, dylint-link and
sccache put it under a single directory. `--strip-components=1` is correct for
the second shape and destroys the first, so the manifest says which rather than
the installer guessing.

`version-args` is how the installed binary is asked its version, and it is not
`--version` for all of them. cargo-llvm-cov and cargo-dylint are cargo
subcommands and want their subcommand name first; `dylint-link` refuses every
argument unless `RUSTUP_TOOLCHAIN` is set and so cannot be asked at all, which
its empty list records. Every one of these was found by running the binary
rather than by assuming, and an assumption here fails on a runner and nowhere
earlier.

`version-lead` is the optional counterpart to `version-args` for the shape of
what comes back. The action verifies the installed binary by looking for the
string `<binary> <version>` in its output, which is what every tool prints
except act: act prints `act version 0.2.89`, so its entry records
`version-lead = "act version"` and the expectation becomes `<lead> <version>`.
An entry that needs a lead and lacks one fails verification on whichever runner
runs the act-workflows job — which is how #583 and #516 found it — so
`test_the_tools_whose_output_is_not_their_name_are_the_expected_ones` records
act as the sole exception and fails when another appears.

`merman-cli` 0.7.0 illustrates an entry built from a release archive rather than
`cargo install`. It carries `x86_64-unknown-linux-gnu`, `x86_64-apple-darwin`
and `aarch64-apple-darwin`, each a `.tar.xz` archive with the binary under
`merman-cli-<target>/merman-cli`, and `x86_64-pc-windows-msvc`, a `.zip`
archive with the binary at the archive root as `merman-cli.exe`; `member` is
what records that difference. There is no `aarch64-unknown-linux-gnu` entry,
because upstream publishes no archive for that target at 0.7.0, so
`install-tool` fails closed there rather than substituting another target's
archive. Each digest was computed from an independent download and matched
against Merman's `.sha256` sidecar, and the entries record
`sidecar-verified = "true"`.

Rules to keep:

- **The pinned digest is the trust anchor, computed from an independent
  download.** A sidecar is a cross-check on the pin's provenance, never the
  source of it. Copying a digest out of a sidecar records only that the sidecar
  agrees with itself.
- **Record the cross-check in `sidecar-verified`.** `true` when upstream
  publishes a sidecar and it agreed, `absent` when it publishes none, `false`
  when one exists and could not be read. cargo-audit and cargo-llvm-cov publish
  none, and that gap is data rather than something to infer from silence. A
  test asserts those two are the only entries without one, so the day either
  starts publishing digests it fails and someone records the cross-check.
- **Dylint is Linux only**, asked for upstream in
  [trailofbits/dylint#2068](https://github.com/trailofbits/dylint/issues/2068).
  A test asserts it is the only Linux-only tool, for the same reason.
- **The resolver is pure.** `scripts/resolve_tool.py` reads the manifest,
  prints `key=value` lines, and performs no side effect. Every failure is a
  `status` line rather than an exception, so one step decides what a failed
  resolution means and there is a single place to look. The one exception is an
  unreadable manifest, which exits 2, because that is this repository's defect
  rather than a condition a caller can cause.
- **No step relies on an `ERR` trap.** An explicit `exit` does not fire one,
  and here most paths exit deliberately, so every terminal path emits its own
  bounded metric.
- **Bash 3.2.** `${NAME+x}` rather than `[[ -v NAME ]]`, and no empty-array
  expansion under `set -u`, because macOS runners ship 3.2. Asserted by the
  manifest tests rather than left to review.
- **Fragments carry no `${{ }}`.** Values arrive through `env:`, so a value
  containing a quote or a newline cannot become shell, and the body can be read
  and tested as shell. Also asserted.

The behavioural tests write each fragment to a file and run `bash <file>`,
which is how the runner invokes it. `bash -c` differs in `$0`, in how a syntax
error is reported, and in the behaviour of a `return` outside a function, and a
test that does not run the fragment at all proves only that somebody typed the
right words. `curl` is stubbed there so the tests can serve a local archive,
which means the real invocation's `--proto '=https'` and its timeouts are
exercised nowhere else and are asserted as contracts instead.

The runner-backed workflow installs a different tool on each of `ubuntu-latest`,
`macos-15` and `windows-latest`, chosen so the matrix covers both archive
shapes and both extractors rather than one tool three times, and calls the
action twice on each to prove the second call is a cache hit.

## `install-whitaker` staging paths on Windows

`RUNNER_TEMP` is a native path, so under Git Bash the staging directory arrives
as `D:\a\_temp/whitaker-installer-release`. GNU tar reads a colon in an archive
path as rmt's `host:path` syntax, so it treated the drive letter as a hostname
and failed with `Cannot connect to D: resolve failed`, after the archive had
already been downloaded and verified.

Two defences, at different levels, and both are deliberate:

- The path is converted with `cygpath -u` in the resolve step, where it is
  first produced, so download, verify, extract, and install all receive the
  POSIX form. Converting in each consumer would leave the next one to remember.
  `cygpath` exists under Git Bash and nowhere else, hence the probe.
- GNU tar is passed `--force-local`, which covers a colon arriving from
  anywhere the conversion does not reach. bsdtar, the bundled tar on Windows
  and macOS runners, exits non-zero on that flag, so it is passed only after a
  version probe identifies GNU tar. The two cases are written as two `tar`
  calls rather than an options array, because macOS runners ship Bash 3.2,
  where expanding an empty array under `set -u` is an unbound-variable error.

Test the conversion by executing the resolve fragment, not by reading it. An
assertion on the fragment's text passes when `cygpath` runs without its result
being assigned, or when it runs after the resolve script, and in both cases
every later step still receives the native path. The tests in
[`test_install_whitaker_windows_paths.py`](../.github/actions/install-whitaker/tests/test_install_whitaker_windows_paths.py)
stub `cygpath` and the resolve script and assert on the value the script
received.

## `export-ubicloud-cache-credentials` action contract

A GitHub Actions runner exposes `ACTIONS_CACHE_URL` and `ACTIONS_RUNTIME_TOKEN`
to action steps only. A `run:` step never sees them. That is why this action's
single step is a pinned `actions/github-script` invocation rather than a shell
fragment: JavaScript running as an action can read the values, and
`core.exportVariable` republishes them through `GITHUB_ENV` for every later
step. Replacing that step with `run:` would export nothing and fail silently,
so the manifest test asserts the pinned reference.

On Ubicloud the cache URL names a proxy on the runner's private network, and
that proxy stores objects in Ubicloud's cache rather than GitHub's. The
evidence for the distinction is direct: cuprum run 33748907011 exported the
proxy URL, ran sccache 0.12 against the v1 service, and landed 167 objects in
Ubicloud's store, while the netsuke run for #664 and rstest-bdd run 33801703494
exported only `ACTIONS_RESULTS_URL`, ran sccache 0.16 against v2, and either
wrote to GitHub or failed outright.

Two consequences the action encodes:

- `ACTIONS_CACHE_SERVICE_V2` is exported empty. sccache's GitHub Actions
  backend selects the v2 service whenever that variable is set, and the proxy
  serves v1, so the runner's value has to be cleared rather than passed through.
- A public cache host fails the step. This is an Ubicloud-only action; on a
  GitHub-hosted runner the variable points at GitHub's endpoint, and exporting
  that under this action's name would send sccache somewhere other than where
  the job believes. Private means an RFC 1918 range, IPv4 loopback,
  `localhost`, or an IPv6 unique-local or loopback address. `localhost` is the
  one name accepted; every other host must be a complete address literal.
  Checking a prefix would accept the DNS name `10.attacker.example` and hand it
  the runtime token, so the address is parsed as a dotted quad, or as an IPv6
  hextet for the unique-local range, before any range is considered.

The proxy URL's path segment is bearer-like, so the action masks the URL as
well as the token, and its single notice names only the host and port. Keep it
that way: a notice carrying the path would publish a credential to the log, and
register the secrets before anything is written, because the runner redacts
only what it already knows.

Every terminal path reports one bounded
`metric ubicloud-cache-credentials.result=<state>` line over a closed set:
`exported`, `missing-cache-url`, `missing-runtime-token`, `invalid-url`, and
`public-host`. Keep the name fixed and the values inside that set, and keep
tokens, URLs, hosts, and error text out of both.

The runner-backed workflow,
`.github/workflows/test-export-ubicloud-cache-credentials.yml`, asserts one
thing only: that the action refuses a GitHub-hosted runner. The success path
cannot be simulated there. The runner supplies its own `ACTIONS_CACHE_URL` and
`ACTIONS_RUNTIME_TOKEN` to every action step and **overrides workflow-level
values of the same names**, so a job that sets a private URL still sees
GitHub's public one inside the action. That was established by observation: an
earlier version of this workflow set a `10.0.0.0/8` URL at job level, the step
log showed it in the declared environment, and the action still read
`artifactcache.actions.githubusercontent.com`.

So the success path belongs to the Node tests, which run the shipped script
directly, and the refusal belongs to the runner, which is the only place a real
GitHub cache endpoint can be put in front of the guard. Do not try to recover
the success path by adding an input that overrides the environment: that would
put a way to bypass the private-host check into the action's public surface.

One thing no hosted runner can prove is that sccache actually writes to
Ubicloud's store rather than GitHub's, so
`.github/workflows/test-ubicloud-sccache-proxy.yml` runs on a real
`ubicloud-standard-2`. It reads the cache variables from a workflow `run:` step
and from a composite action's `run:` step, which is the platform assumption the
whole design rests on, then runs `setup-rust` and asserts a `ghac` cache
location with no write errors. It compiles one empty crate and finishes in well
under a minute; a paths filter keeps it off pull requests that cannot change
the answer, because the runner is billed.

Callers set `RUSTC_WRAPPER` and `SCCACHE_GHA_ENABLED` after this action and
before any step that starts an sccache server, because sccache reads the cache
configuration once at server start and keeps it for that server's life.

`setup-rust` now makes the same decision itself, and a job using it needs no
credentials step; see
[ADR 0005](adrs/adr-0005-runner-aware-sccache-backend.md). This action keeps
its contract, including failing on a public host, for jobs that need the
credentials for something else. `setup-rust` recognizes credentials this action
already exported by the cleared `ACTIONS_CACHE_SERVICE_V2` and does not export
them again. Its copy of the private-address check must stay identical to this
one, and a contract in the `setup-rust` tests fails when they drift.

## `install-whitaker` action contract

The composite action's built-in cache restores
`${{ steps.validate-inputs.outputs.installer-path }}` and
`~/.local/share/whitaker`. The `cache-provider` input defaults to `github`;
`external` skips the built-in cache when the caller mounts both states through
another provider.

Its key is the following expression:

```text
whitaker-${{ runner.os }}-${{ runner.arch }}-${{
  steps.validate-inputs.outputs.installer-version }}-${{
  hashFiles('dylint.toml') }}-${{
  steps.validate-inputs.outputs.cargo-home }}
```

The `cargo-home` input defaults to `~/.cargo` and controls the cached installer
location. The step expands a leading `~` against `HOME`, validates the path,
adds the Windows executable suffix when required, and records the installer
path for the cache and later execution. The `installer-version` input defaults
to `0.2.11`; validation refuses anything older than the floor, `0.2.9`,
described under [The installer floor](#the-installer-floor), and validation
refuses anything older.

On a miss, a `Resolve Whitaker release` step selects the runner's supported
release target and resolves the expected digest, then dedicated
`Download Whitaker release`, `Verify Whitaker release`,
`Extract Whitaker installer`, and `Install Whitaker installer` steps each
perform one part of the lifecycle. Unsupported platforms, missing assets, and
checksum failures stop the action. There is deliberately no Cargo or
source-build fallback. The contract is covered by the test suite in
`.github/actions/install-whitaker/tests/`, including cache ownership, official
release selection, cache reuse, digest precedence, and failure boundaries.
Those tests drive the shipped fragments through the shared harness described
under `install-mdtablefix`, which runs each fragment from a file the way a
runner does. This action reports its failures from `ERR` traps, and that
reporting is only observable when the fragment is invoked that way. The one
exception is the installer's own exit status in `Run Whitaker installer`, which
is reported explicitly: bash 3.2 on the macOS runners does not run the trap for
a failing subshell.

### Binary-only installs

[ADR 0006](adrs/adr-0006-binary-only-whitaker-install.md) records why the
action installs published binaries only. The `Run Whitaker installer` step
implements it:

- The installer always receives `--no-source-fallback`, so a missing published
  lint library or Dylint tool archive fails before Cargo starts.
  `cranelift: true` adds `--cranelift`; there are two literal invocations
  rather than an options array, because bash 3.2 errors on an empty array under
  `set -u`.
- Validation refuses a non-empty `suite-version`, which stays declared only so
  that setting it errors. `allow-suite-pin` no longer exists. `cranelift` must
  be `true` or `false`.
- The step prepends the installer's tool directory to `PATH` and appends it to
  `GITHUB_PATH`: `%USERPROFILE%\.local\bin` on Windows (converted with
  `cygpath`), otherwise `XDG_BIN_HOME` or `~/.local/bin`. The installer proves
  cargo-dylint by running `cargo dylint`, which finds its subcommand only on
  `PATH`, and the Windows images lack the directory.
- stdout and stderr are captured to separate files. stderr is replayed after
  the installer exits. Both are searched for a fallback notice, because the
  installer reports a Dylint tool's fallback on stderr and the suite's on
  stdout. A notice fails the step in every mode.
- `ci-mode` only decides whether `Verify the published lint assets` runs first.

The step records `whitaker-installer.suite=default-branch-tip`,
`whitaker-installer.suite-source=<prebuilt|source>` and, from the asset check,
`whitaker-installer.suite-toolchain=<toolchain>` and
`whitaker-installer.rolling-assets=<complete|missing|unsupported-runner>`.

An external volume must mount the suite's parent (`~/.local/share`) rather than
the terminal `~/.local/share/whitaker` path. Whitaker treats an absent child as
a fresh install and an existing child as a Git checkout; a cache volume makes
its mount point exist even when empty, so mounting the child causes the
installer to attempt `git pull` in a non-repository.

### Digest manifest and trust anchor

The archive's SHA-256 digest is pinned in
`.github/actions/install-whitaker/installer-digests.sha256`, a plain
`sha256sum` manifest that sits beside `action.yml` and is reviewed with it.
Each line pairs a digest with an asset filename, for example:

```text
7ab59318fe717e1638cfa39a0055cc6da66e53ffa1b9d6a54470f567120b238f  whitaker-installer-aarch64-apple-darwin-v0.2.9.tgz
```

This pinned manifest is the trust anchor, not the release's own `.sha256`
sidecar. The `Verify Whitaker release` step still downloads the sidecar and
compares it with the archive digest it just verified, but only as a consistency
check: a compromised release could publish a matching sidecar for a tampered
archive, whereas it cannot change a digest already committed to this repository.

To extend the manifest, compute each new digest locally from an independently
downloaded archive with `sha256sum`, then cross-check it against the release's
own `.sha256` sidecar for that asset. A disagreement between the two blocks the
change. Never copy a digest from the sidecar alone; the sidecar is a check on
the locally computed digest, not a source for it.

The optional `installer-sha256` input supplies a digest for an asset the
manifest does not pin. The `Resolve Whitaker release` step applies a
manifest-first precedence rule: when the manifest pins the resolved asset, that
pinned digest is the anchor (`whitaker-installer.trust-anchor=pinned`), and a
supplied `installer-sha256` that disagrees with it is rejected before any
download (`whitaker-installer.digest=conflict`). Only when the manifest does
not pin the asset does a supplied `installer-sha256` become the anchor
(`whitaker-installer.trust-anchor=input`). An asset with neither anchor fails
before any download (`whitaker-installer.digest=unpinned`).

### Runner requirements

The action targets the runner operating-system and architecture pairs the
`Resolve Whitaker release` step's case statement maps to a release target:
Linux X64, Linux ARM64, macOS X64, macOS ARM64, and Windows X64. Every step
declares `shell: bash`, so the runner must provide Bash.

Beyond Bash, the runner must provide:

- `curl`, for downloading the release archive and its `.sha256` sidecar.
- A SHA-256 utility: the `Verify Whitaker release` step uses `sha256sum` when
  it is present and falls back to `shasum -a 256` otherwise, as it does on
  macOS runners.
- `tar`, which extracts both archive formats. bsdtar, the bundled `tar` on
  Windows and macOS runner images, reads zip archives as well as gzip ones, and
  GNU tar detects gzip without an explicit flag, so the same
  `tar -xf ... --strip-components=1` invocation works across every supported
  pair. `unzip` is deliberately not required, since it is absent from some
  Windows runner images.
- `RUNNER_TEMP` set to a writable directory. The `validate-inputs` step
  rejects an unset `RUNNER_TEMP` alongside the action's other input
  preconditions, so the action fails before any download, because the download
  is staged beneath it.

### Resolution and publication split

`Resolve Whitaker release` and `Publish Whitaker resolution` divide the
release-resolution lifecycle into a pure query and its one externally visible
consumer:

- `Resolve Whitaker release` is a thin adapter. It runs
  `scripts/resolve-release.sh`, captures everything the script prints on
  stdout, and writes that captured record to the step's `resolution` output. It
  has no other effect, beyond an `ERR` trap that reports a genuine internal
  failure (the script being unreadable, or a shell builtin such as `awk` dying)
  rather than an expected resolution outcome.
- `Publish Whitaker resolution` is the only step that turns the record into
  anything a caller or reviewer can observe: it writes the step outputs later
  steps consume (`needs-install`, `asset`, `extension`, `installer-name`,
  `expected-sha`, `trust-anchor`, `staging-dir`), emits job-summary metrics,
  prints `::notice` and `::error` annotations, and decides whether the job
  fails.

Keeping resolution pure and separate from publication lets the action's test
suite exercise `resolve-release.sh` directly, without stubbing GitHub Actions
outputs, annotations, or the job summary.

### The `resolve-release.sh` contract

`scripts/resolve-release.sh` reads named environment variables set by
`Resolve Whitaker release` (`RUNNER_OPERATING_SYSTEM`, `RUNNER_ARCHITECTURE`,
`WHITAKER_DIGEST_MANIFEST`, `WHITAKER_INSTALLER_PATH`,
`WHITAKER_INSTALLER_SHA256`, `WHITAKER_INSTALLER_VERSION`,
`WHITAKER_INSTALLER_VERSION_PATH`, and `WHITAKER_STAGING_DIR`) and prints a
`key=value` record on stdout, one field per line. It writes no file, emits no
job-summary metric, and prints no workflow annotation; every externally visible
effect belongs to the publication step. An expected resolution failure — an
unsupported runner, or a digest that cannot be resolved — is reported as an
`error` record on stdout, not as a non-zero exit. A non-zero exit is reserved
for a genuine internal failure, which is why the script omits `errexit` and
lets its caller own the `ERR` trap.

The record's `status` field takes one of three values:

- `cached` — an executable installer is already present at
  `WHITAKER_INSTALLER_PATH` and its version marker names the requested version.
  No other field is printed.
- `install` — the release must be downloaded. The record also carries
  `asset`, `extension`, `installer-name`, `expected-sha`, `trust-anchor`, and
  `staging-dir`. When a cached installer exists but names a different version,
  the record also carries `stale-version`.
- `error` — resolution could not proceed. The record also carries
  `error-kind` and `error-message`.

The `error-kind` field takes one of five values, each produced by a different
check in the script:

- `unsupported-runner` — the runner operating-system and architecture pair
  has no mapped release target. This is checked before any cache reuse, so a
  cached installer cannot mask an unsupported runner.
- `digest-conflict` — the manifest pins a digest for the resolved asset and
  the supplied `installer-sha256` disagrees with it.
- `unpinned-digest` — the asset has neither a pinned digest nor a supplied
  `installer-sha256`.
- `manifest-unreadable` — the digest manifest exists but could not be read.
- `version-marker-unreadable` — the installed-version marker exists but could
  not be read.

The two `unreadable` kinds matter more than they look. An absent manifest or
marker is a result, meaning nothing is pinned or nothing is cached, but one
that exists and cannot be read is a failure. Degrading it to the absent case
would silently fall back to the caller's digest, report a pinned asset as
unpinned, or reuse a cached installer of unknown version. The lookup helpers
therefore return a distinct non-zero status for a read failure, and every
caller propagates it.

`Publish Whitaker resolution` maps `digest-conflict`, `unpinned-digest`,
`manifest-unreadable`, and `version-marker-unreadable` to the
`whitaker-installer.digest=conflict`, `whitaker-installer.digest=unpinned`,
`whitaker-installer.digest=unreadable`, and
`whitaker-installer.cache-entry=unreadable` metrics respectively;
`unsupported-runner` has no dedicated metric and falls through to the generic
`whitaker-installer.failure=install` metric.

### Version marker and cache reuse

Alongside the installer binary, the action writes a version marker file
(`.whitaker-installer-version`, recorded in
`steps.validate-inputs.outputs.installer-version-path`) and caches it beside
the installer. `resolve-release.sh` reuses a cached installer only when this
marker names the exact version requested by `installer-version`; any other
content, including no file at all, is treated as a cache miss for reuse
purposes.

This check matters most for `cache-provider: external`. With the built-in
`github` cache, a `installer-version` bump changes the cache key, so a stale
installer is never restored in the first place. With an external, caller-
mounted Cargo home, nothing rotates the mount when `installer-version` changes:
without the marker check, a persistent Cargo home would keep serving an
installer built for an older version indefinitely, regardless of what the
caller now requests. The marker check makes version correctness independent of
how the cache is provisioned.

A stale or absent marker is reported as `whitaker-installer.cache-entry=stale`
in the job summary, and the action falls through to a freshly verified download
of the requested version.

### Transfer and job-summary telemetry

`Download Whitaker release` fetches the release archive and its `.sha256`
sidecar in two separate `curl` invocations, and reports each transfer with both
a `::notice title=Whitaker installer transfer::` annotation and a
`whitaker-installer.transfer.<part>=...` job-summary metric, where `<part>` is
`archive` or `sha256`. Each report names the outcome (`ok` or `failed`), the
HTTP status code, the downloaded byte count, the elapsed time in seconds, and
the retry attempt count.

The attempt count depends on `curl`'s `num_retries` write-out variable, which
was added in curl 8.9.0. The step compares the runner's `curl --version` against
`8.9.0` before adding `%{num_retries}` to its `--write-out` format, and reports
`attempts=unknown` when the runner's curl predates that version.

The job summary carries these metric names, read from `action.yml`:

- `whitaker-installer.cache=<state>`, where `<state>` is `disabled`, `hit`, or
  `miss`.
- `whitaker-installer.cache-entry=stale`.
- `whitaker-installer.path=cache`, `whitaker-installer.path=official-release`.
- `whitaker-installer.trust-anchor=<anchor>`, where `<anchor>` is `pinned` or
  `input`.
- `whitaker-installer.digest=conflict`, `whitaker-installer.digest=unpinned`,
  `whitaker-installer.digest=mismatch`,
  `whitaker-installer.digest=sidecar-mismatch`,
  `whitaker-installer.digest=verified`.
- `whitaker-installer.transfer.archive=...`,
  `whitaker-installer.transfer.sha256=...`.
- `whitaker-installer.failure=resolve`, `whitaker-installer.failure=install`,
  `whitaker-installer.failure=execution`.
- `whitaker-installer.suite=default-branch-tip`,
  `whitaker-installer.suite-source=<prebuilt|source>`,
  `whitaker-installer.suite-toolchain=<toolchain>`,
  `whitaker-installer.rolling-assets=<complete|missing|unsupported-runner>`.
- `whitaker-installer.result=success`.

### The installer floor

No lane may ask for a Whitaker installer older than 0.2.9, and the action's own
`installer-version` default may not sit below it either. 0.2.9 is the first
installer with `--no-source-fallback`, which the action always passes, so an
older one fails the run. The floor was 0.2.7 before that: below 0.2.7 the
installer compiles `dylint-link` from crates.io instead of installing the
published artefact, and since 2026-09-17 that build needs rustc 1.91 while this
repository pins 1.89, a failure that only shows on a cold installer cache.

`tests/workflows/test_whitaker_installer_floor.py` enforces the floor, reading
every workflow with a `.yml` or `.yaml` extension in any case:

- A step runs the action when its `uses:` is `./` or `$/` followed by
  `.github/actions/install-whitaker`. The match is on the path, so a trailing
  slash still counts. A pinned reference to another repository runs whatever
  that ref holds, and is not read.
- A bare `${{ env.NAME }}` resolves against the step, then the job, then the
  workflow, which is the order GitHub searches, and never against another job.
  Any value that is not one to three numeric components after that is refused
  as unreadable rather than accepted.
- Versions compare numerically, component by component, so `0.10.0` sits
  above the floor and `0.2` sits below it.
- The workflow directory and the action manifest are passed into the readers
  explicitly. A directory that cannot be listed fails and names the directory,
  and a workflow that cannot be read, cannot be parsed, or has the wrong shape
  fails and names the file. Neither reads as having no lanes.
- At least one job must run the action. A step that omits `installer-version`
  counts, because it installs Whitaker on the action's default, which the
  default rule holds to the floor.

`tests/workflows/test_whitaker_floor_readers.py` covers those readers against
synthetic workflows. Raising the floor is a decision, because every lane and
every consumer has to move with it.

### The Dylint bootstrap

From installer 0.2.11 the action provisions Whitaker's Clippy snapshot, because
Dylint 6.0.1 cloned Clippy `master`. `scripts/resolve-snapshot.sh` is pure: it
reads `clippy-snapshots.tsv` (installer version, Clippy commit, Dylint version
and toolchain) and `snapshot-digests.sha256` (the pinned bundle digest) and
prints either `status=none` for an older installer, `status=install` with the
bundle, sidecar, commit, expected digest and trust anchor, or `status=error`
with a kind (`table-unreadable`, `unlisted-version`, `table-invalid`,
`manifest-unreadable`, `digest-conflict` or `unpinned-digest`). A failed read
is an error, never an empty answer. A pinned digest wins over the
`clippy-snapshot-sha256` input; a conflict fails.

The bootstrap steps run in this order: resolve, locate, cache, verify the
cache, download, then (after the installer) verify the result.
`scripts/bootstrap-paths.sh` derives the bootstrap root from the installer's
project directories before the installer runs, and parses its `--dry-run`
report afterwards; the final step compares the two, so a wrong derivation fails
loudly. Its parser is tested against a capture of the published 0.2.11 binary
(`tests/fixtures/dry-run-0.2.11-installed.txt`, `bootstrap-0.2.11.json`).

The bootstrap directory is its own cache entry, keyed by runner, installer
version, Dylint version, Clippy commit, toolchain and `bootstrap-cache-salt`. A
restored bootstrap is verified and only the directory named
`whitaker-bootstrap` is ever wiped. The download is checked against the pin and
the release sidecar, handed to the installer with `--clippy-snapshot-bundle`,
and reports transfer telemetry. Nothing is written to `GITHUB_ENV`: the
`whitaker` wrapper alone carries the driver configuration. The final step puts
the installer's directory on `GITHUB_PATH` for the wrapper, and checks the
wrapper file rather than resolving the command, because the Windows wrapper is a
`.ps1` script. Whitaker marks a driver ready by its file identity, which a
cache restore cannot preserve, so a restored bootstrap saves the download but
not the driver build; the cold lane proves in-place reuse instead. Executable
fragment tests are in `test_install_whitaker_bootstrap_runtime.py`, and the
fresh-runner lanes are in
`.github/workflows/test-install-whitaker-bootstrap.yml`.

The contract in full. Inputs: `installer-version` (default 0.2.11, floor 0.2.9),
`clippy-snapshot-sha256` (a digest for a bundle the action does not pin) and
`bootstrap-cache-salt` (letters, digits, dot, underscore and hyphen, at most 64
characters, mixed into the bootstrap cache key). Outputs: `clippy-snapshot` and
`driver-directory`, the verified generation and the directory the driver is
built into, and `bootstrap-cache-state`, one of `empty`, `restored` or `wiped`;
all three are empty before installer 0.2.11. The wrapper sets
`DYLINT_LIBRARY_PATH`, `DYLINT_CLIPPY_REPO` and `DYLINT_DRIVER_PATH` for each
run; the action sets none of them, and bare `cargo dylint` is unsupported. The
runner needs a writable `runner.temp` for the download staging directory and
crates.io access for Dylint's registry dependencies, but no access to public
Clippy. A pinned digest wins over the input, a conflict fails, and with neither
the step fails as `unpinned-digest`. Installers before 0.2.11 resolve to
`status=none` and skip every bootstrap step. The decision is recorded in the
addendum to [ADR 0006](adrs/adr-0006-binary-only-whitaker-install.md).

## `install-makeutil` action contract

The action installs makeutil's prebuilt static binary and never builds it. Its
implementation is Python 3 standard library only, so it needs no dependency
beyond the runner's `python3`, and it calls no `cargo` or `cargo-binstall`; a
contract test in
`.github/actions/install-makeutil/tests/test_install_makeutil_action.py` fails
if either appears in a step.

### Resolution and installation are separate steps

`install_makeutil.py resolve` has a query half and a command half.
`resolve_plan` is the query: value-based validation of the version and digest
override, the runner-to-target mapping, the pinned digest lookup, the release
URLs and the cache key, returned as a typed `InstallPlan`. It touches no
filesystem and reads no environment: its `PlanRequest` carries an already
resolved `bin_dir`. `_run_resolve` is the command. It acquires the home
directory, resolves and validates `bin-dir` through `makeutil_bin_dir` (the one
place path resolution can fail, mapped to `InvalidInputError`), calls
`resolve_plan`, and alone writes the step outputs, the summary and the
annotations. A missing `bin-dir` is planned, not made.
`install_makeutil.py install` is the command: it downloads, verifies, makes
`bin-dir` and stages the binary. The split lets the action place an
`actions/cache` step, keyed on the plan, between the two.

`makeutil_plan.py` owns the digest table, the runner mapping and `resolve_plan`;
`makeutil_bin_dir.py` owns `bin-dir` validation; `makeutil_verify.py` owns the
downloader and the install policy; `makeutil_store.py` owns the filesystem; and
`install_makeutil.py` owns the CLI, the step outputs and the metrics. The
runner mapping is `Linux/X64` to `x86_64-unknown-linux-musl` and `Linux/ARM64`
to `aarch64-unknown-linux-musl`; nothing else is supported.

### Trust model

The pinned digest table in `makeutil_plan.py` is the trust anchor, keyed by
version and target. The release's `.sha256` sidecar is a second, independent
check: it must agree with the table and must name the expected asset. Both are
checked before any byte reaches `bin-dir`. The downloader is HTTPS only, sizes
its read against a 50 MiB cap, and carries a 30-second timeout. Its opener is
built from `OpenerDirector` with only the proxy, HTTPS, redirect and error
handlers, so a redirect to `http://`, `ftp://` or `file://` fails as an unknown
URL type before any request. `_https_only_opener` takes an optional HTTPS
handler so tests can serve canned responses and prove both refused and followed
redirects.

The table pins three versions, each for both musl targets: `0.1.2`, the
`version` default, and `0.1.1` and `0.1.0`, which stay installable by naming
them. Every digest is copied from the release's own `.sha256` files, never
computed here. The real-install workflow (`test-install-makeutil.yml`)
explicitly installs `0.1.2` on both architectures, passing
`MAKEUTIL_TEST_VERSION` to `version`, and asserts `makeutil --version`, so a
wrong digest fails there against the published asset. It does not exercise the
default chosen when `version` is omitted; `test_the_inputs_are_exactly_these`
pins that default. Adding a release means adding its two digests to the table,
moving the default in `action.yml`, and moving `MAKEUTIL_TEST_VERSION` in that
workflow, together.

### Cache ownership and re-verification

The action owns one cache, keyed
`install-makeutil-<version>-<target>-<digest>`. A restore is re-verified
against the pinned digest, its mode is set, and it is replaced on a mismatch. A
`StoreError` reading or re-moding a restored entry becomes `install-failed`. The
`install` step receives the cache step's `cache-hit` output so it can report
`install-makeutil.cache` as `hit`, `miss` or `stale`, the last being a restored
entry that was rejected. When the install fails after a restore (`cache-hit` is
`true`), the rejected restored file is removed so it cannot stay usable; a file
the cache did not supply is left as found.

### Bounded metrics

`install-makeutil.result` is the terminal outcome over a closed vocabulary. The
README table lists every value. `makeutil_verify.py` declares the six values
the install path decides (`cached`, `installed`, `digest-mismatch`,
`sidecar-mismatch`, `download-failed`, `install-failed`); `install_makeutil.py`
adds `invalid-input`, `unsupported-platform` and `unknown-version` for the
`resolve` refusals. The contract tests hold the README against the union;
`install-makeutil.cache` ranges over `hit`, `miss` and `stale`. Neither carries
a URL, a digest or a path. Failures also emit an `::error` annotation. The
action emits no tracing spans: it is a short composite step whose boundaries
are the four named steps and the two metrics, and a GitHub job already times
each step.

### Ports and adapters

`install_makeutil` takes two injected dependencies. The downloader is a
callable, and the installed binary sits behind the `BinaryStore` protocol in
`makeutil_store.py`: `digest`, `make_executable`, `install`, `discard` and a
`location`. The production `FilesystemBinaryStore` is the only adapter that
creates, re-modes, replaces or deletes the binary. It uses `os` and `tempfile`
for that and maps every `OSError` to a `StoreError`, so storage failure is a
typed outcome of the port and the policy reports it as `install-failed`. Other
filesystem use is named separately: `makeutil_bin_dir.py` resolves and
validates paths, and the command layer writes `GITHUB_OUTPUT` and
`GITHUB_STEP_SUMMARY` directly. Policy tests use an in-memory store; the
adapter is tested against real temporary directories, injecting an error only
for a write or `chmod` failure a filesystem will not produce on demand.

The command layer treats a failure to write `GITHUB_OUTPUT` or
`GITHUB_STEP_SUMMARY` as a reported error rather than a traceback. It writes
those files directly rather than through a publisher port: they are the
action's only channel to the workflow and there is one caller.

`InstallPlan` still carries `Path` values, release URLs and a cache key, so the
plan is not free of vendor representation. Introducing a separate domain model
(`Runner`, `Target`, `Digest`) with adapters to translate it was considered and
declined: the plan has one producer and one consumer, and the extra layer would
restate the same fields under different names.

When this boundary changes, update `action.yml`, the README, the changelog, the
users' guide and these tests together.

## `install-prover-tools` action contract

`.github/actions/install-prover-tools/action.yml` defaults `prover-tools-sha`
to one reviewed `rust-prover-tools` revision, currently `74b3faf3…`. The
default decides the installer and every digest it checks. A consumer that
passes its own `prover-tools-sha` takes that revision's requirements instead:
an older revision may install the quickinstall frontend, which needs only glibc
2.16, and a revision before `f3ac307e` has no `kani snapshot`.

The tests do not restate the revision. The plan tests in
`tests/test_prover_plan.py` read it from `action.yml`. The manifest test in
`tests/test_install_prover_tools_action.py` checks that the default is a full
SHA and that the README input table and the newest "Repin the default"
changelog bullet name the same first eight characters, so a default raised
without its documentation fails. Raising the default therefore touches
`action.yml`, the README table, the changelog bullet and this paragraph, which
no test reads.

The default revision installs the Kani 0.67.0 Linux x86_64 frontend from
`rust-prover-tools`' immutable `kani-frontend-0.67.0-r1` release and refuses a
host below glibc 2.39 before any download. A consumer job on the default legacy
Kani path must run on Ubuntu 24.04 or newer.

## This repository's coverage publication

The decision and what it costs are recorded in
[ADR 0004](adrs/adr-0004-main-owns-codescene-coverage.md).

This repository follows CV-005, main-owned CodeScene coverage. No workflow a
pull request can start contacts CodeScene, and one push-to-`main` publisher
owns both the upload and the ratchet baseline.

The `coverage` job in `ci.yml` generates serial, source-scoped coverage on pull
requests and compares it with the baseline the latest `main` push wrote. It
passes `with-ratchet: 'true'` and `publish-artefact: 'false'`: the publisher
owns publication, so the pull-request report stays local to its job. The job
does not invoke CodeScene, receive `CS_ACCESS_TOKEN`, or check out full Git
history.

`coverage-main.yml` regenerates the same coverage after every push to `main`,
saves the next baseline, and uploads it to CodeScene. It alone receives
CodeScene credentials. Its upload step is guarded on
`github.ref == 'refs/heads/main'` as well as the credential, because a
`workflow_dispatch` run selects its own ref and the push filter says nothing
about it; without the ref half, a dispatch from a feature branch would publish
that branch's coverage as the trunk's. The contract reads the guard as a
conjunction, through `conjuncts` in `tests/workflows/workflow_expressions.py`:
it splits the condition on its top-level `&&` and refuses any `||` outside a
string literal. A substring search is not enough, because appending
`|| github.event_name == 'workflow_dispatch'` keeps both terms in the text and
makes neither required. The refusal is what carries the rule, because the
contract permits extra conjuncts that narrow the guard: in
`<required> && github.actor != 'x' || github.event_name == 'workflow_dispatch'`
every required term is still a whole conjunct once the `||` is ignored. That
case is the one `test_workflow_expressions.py` uses to prove the refusal; an
appended `|| dispatch` alone also breaks the credential term, so it fails with
or without the refusal and proves nothing about it.

The workflow's `concurrency` group is keyed on the ref alone,
`coverage-main-${{ github.ref }}`, and the contract asserts that expression
exactly. With one group, publications never overlap, and the survivor of any
replacement is the newest trigger, whose commit is the newest on `main`, so
uploads from triggered runs (push and dispatch) land in commit order; a group
keyed on the event as well would let an earlier dispatch finish after a newer
push and upload older coverage last. A manual "Re-run jobs" on an older run is
outside that claim: it keeps the run's commit, so it is an operator action that
republishes that commit's coverage and baseline until the next push supersedes
them. The contract adds no check that the run's commit is still `main`'s head;
re-running an old publication is a deliberate operator choice, and the next
push restores the order. It never cancels a running publisher, because a
cancelled publisher abandons both its upload and its baseline write, and the
contract accepts `cancel-in-progress` only when it is absent or literally
false. GitHub keeps one pending run per group and a newer trigger replaces it.
Two known exceptions follow. A dispatch that replaces a pending push uploads
the same or a newer commit, but `generate-coverage` saves the ratchet baseline
only on a push, so the baseline stays one commit behind until the next push.
And a Dependabot automerge made with `GITHUB_TOKEN` fires no push, so its merge
reaches the publisher only with the next push; there is deliberately no
`schedule` trigger.

The credential is in no `env` on the publisher job, at any scope: the upload
action is composite and would pass a step-level `env` on to its nested artefact
and cache steps, and it binds the token itself from its `access-token` input.
Its presence is stated positively instead. A check step with an `id` and no
`if:` runs the sole command
`echo "available=${{ secrets.CS_ACCESS_TOKEN != '' }}" >> "$GITHUB_OUTPUT"`,
whose expression evaluates to `true` or `false` before the shell runs. The
upload's `if:` requires that output and the trunk ref, and it passes
`access-token: ${{ secrets.CS_ACCESS_TOKEN }}` directly. A guard on an `env`
binding would be a prohibition: with the binding deleted it is simply false,
the upload skips on every push, and nothing turns red. `publisher_binding.py`
holds the readings: `upload_problems` for the check, guard and input, and
`credential_environments` for the refusal.

Every coverage step, on both sides, sets `language: python` and
`python-source: workflow_scripts`. The scope is half of the baseline contract:
it fixes the population the percentages describe, so a lane that dropped it
would compare a whole-repository figure with a scoped baseline while still
naming the same file.

One workflow advances the baseline, and it serves no pull request.
`publish-baseline` defaults to `auto`, which saves on a push to `main` whatever
started the run, so a lane that serves pull requests and also runs on such a
push becomes a second writer and races the publisher. lading met exactly that
shape. The actions also exclude `pull_request` and `pull_request_target` from
every baseline save, including in `publish-baseline: always` mode: that is the
behaviour contract held by
[`test_ratchet_baseline_publication.py`](../.github/actions/tests/test_ratchet_baseline_publication.py),
which evaluates the shipped save and hand-over conditions against recorded
inputs with a stub cache sink.

No workflow a pull request can reach may name `codescene.io`, hold
`CS_ACCESS_TOKEN`, run `cs-coverage check` or `cs-coverage upload`, or use the
CodeScene action in any mode but `install`, and no job in one may forward
`secrets: inherit`. The credential is read wherever a reference can sit: a
`run:` body, an action input, an environment key or value at any scope, and a
named `secrets:` forward. `inherit` forwards it without naming it, to a callee
that may live in another repository where no clause here can read it, so it is
refused where it is written and a pull-request job forwards what it needs by
name. The host clause is the one that matters most: a step can reach the
project API with a plain `curl` naming none of the others, and every remaining
assertion would still pass. The host comparison is case-insensitive because a
DNS name is, while the credential is compared exactly because an environment
variable name is case-sensitive; the fold lives in the reader, so removing it
fails a test rather than passing at every call site.

The scan reads the parse rather than the file text. A comment contacts nothing,
and explaining in prose why a lane must not name the credential made the lane
name it. Walking the parse keeps the `run:` bodies, which is the hiding place
that mattered, and drops what GitHub itself drops. The walk covers the whole
document rather than a list of sections known to run something: a workflow-level
`defaults.run.shell` wraps every `run:` step in the file, and a reading of
`jobs` and `env` alone passed a shell that reaches the host. The readers are
pure over the documents they are given; the contract's fixture reads this
repository's workflows when the tests run, not at import.

A `runs-on` of `${{ matrix.os }}` is resolved through that one matrix dimension,
`include` entries among its values, so a `python-version` beside it is not
read as a platform the publisher must ratchet.

Both lanes name the same ratchet baseline path,
`.coverage-baseline.workflow-scripts.python`. A lane reading a path the
publisher never writes ratchets against zero. The path is also how a scope
change starts a fresh generation: narrowing `python-source` changes the
measured population, so percentages either side of the change are not
comparable and the previous baseline has to be left behind rather than compared
with.

The ratchet baseline is keyed by `runner.os`. Any platform lane that arms the
ratchet on pull requests must also run on the trunk push, or its baseline is
never written and the pull-request comparison reads an empty file. This
repository generates coverage on Linux only, on both sides.

The uploader's own contract is split along the same line. What contacts nothing
stays on the pull-request lane, because a pull request that changes
`upload-codescene-coverage`, its CLI manifest or the pinned version is the one
that needs it. `test-upload-codescene-coverage.yml` runs on every such pull
request: it proves the runner starts cold, installs the pinned CLI through the
action's `install` mode, asserts the resolved version offline, checks the
Slipcover fixtures are present and well formed, and drives the installer's
refusals. It holds no credential and names neither the service nor its gate
subcommand. `test_check_mode.py` requires its job guard whole, and requires the
cold check and the fixture check each as a whole script on a step with no
`if:`, comment lines aside. The cold check must also run before the install
step, which must use the local action with no `if:`. A script that only
contains the check's text, such as one behind `false &&` or with its `exit 1`
dropped, fails the contract.

`test-codescene-parser-proof.yml` holds the half that contacts the service.
`cs-coverage check` reads the CodeScene project configuration over the network
and needs `CS_ACCESS_TOKEN`, so it is dispatch-only, and its job runs only when
`github.ref` is `refs/heads/main`, because a dispatch selects its own ref and
the selected ref's workflow content runs with the repository secret. Run it by
hand from `main` when the action, its manifest, or the pinned version changes.
The action keeps its `check` mode for external callers; this repository does
not use it in pull-request CI. Each of its commands is a step's sole command
with no `if:`, and the contract requires them exactly, because a shell block
holding `false && git fetch ...` still contains the command's text: the default
branch is fetched with full history, the merge base is checked, and
`scripts/prove_parser.py` runs `cs-coverage check` on each fixture. The
script's verdicts (the known 1.0.101 parser break, a failing exit status, and a
missing `PASS`) are driven directly in `test_prove_parser.py`, and
`test_cold_runner_parser.py` runs the step's own `run:` against a stand-in CLI.

The boundary therefore has two halves, and the contract asserts both: no
pull-request-reachable workflow reaches the service, and the offline proof is
still reachable from a pull request. Without the second half, deleting the
proof outright would satisfy every other rule.

`tests/workflows/test_main_owned_coverage.py` holds the contract, over readings
that live in `workflow_boundary.py` beside it and are driven on chosen inputs in
`test_workflow_boundary_reading.py`. The pull-request clauses are functions
over parsed workflows in `pull_request_boundary.py`, so
`test_pull_request_boundary.py` can feed them the probe that found the closure
hole (a `workflow_call`-only file, called with `secrets: inherit`, curling the
project API with the credential) and prove the contract's own code refuses it.
It enumerates `.github/workflows/*.yml` rather than naming files, so a workflow
added later is covered the day it appears, and it follows job-level `uses:`
into local reusable workflows, so a CodeScene call one file away from a
pull-request trigger is still inside the boundary. A local call is matched by
its shape, not by a list of prefixes: a leading `./` or `$/` and any `@ref` are
dropped, the remainder is normalized, and the call is local when it resolves
under `.github/workflows/`. A reader that stopped recognizing a call when its
spelling changed would take the callee out of every clause in silence, while
recognizing one spelling too many only adds prohibitions, so the reading errs
that way. It reads the `on:` key under both the string key and the boolean
`True` that PyYAML resolves an unquoted `on:` to; a reader that consults only
the string key sees no triggers anywhere and every boundary drawn from it
passes over an empty set. The trigger readers live in `workflow_triggers.py`,
and they accept all three shapes GitHub does: a bare event name, a list, and a
mapping. A list read as a mapping stringifies into one event named after the
whole list, and the workflow escapes every pull-request clause. A workflow that
spells the key both ways, quoted `"on":` beside unquoted `on:`, is refused
outright: GitHub merges the two, and a reader consulting one is blind to the
other's events. A `$/` reference carrying an `@ref` is refused too. The closure
still reads it as local, so its callee stays inside every clause, but the
spelling is fixed rather than relied on.

Whether a push reaches `main` is read from the push filter as GitHub applies it.
`branches` may be a list or a single string, its patterns are globs read in
order with a later `!` pattern excluding what an earlier one matched,
`branches-ignore` excludes, and a push filtered on tags alone runs for no
branch. The publisher and the second-writer rule both rest on this reading, and
a lane pushing on `'**'` is a second writer as surely as one naming `main`.

## `upload-codescene-coverage` check-mode contract

The `gate-applicability` step runs only when `inputs.mode` is `check`. It
compares the non-empty `github.base_ref` with
`github.event.repository.default_branch`. When they differ, it writes
`skip=true` to `GITHUB_OUTPUT` and emits a warning explaining that the base is
not an analysed branch. An empty base does not trigger this skip, which keeps
the applicability check usable outside a pull-request event.

The applicability output is the boundary for the rest of the action. Every
following step — coverage-path resolution, installer download, GitHub artefact
upload, cache and CLI installation, PATH setup, and the upload/check commands —
must require `steps.gate-applicability.outputs.skip != 'true'`. Do not add a
check-mode step outside that guard unless it is deliberately meant to run for
skipped pull requests. The tests read each guard through
`tests/workflows/workflow_expressions.py`: the term must be a top-level `&&`
conjunct, and a guard with an unquoted `||` requires nothing, so
`<term> || true` fails where a substring search would pass. The upload and
check steps' `inputs.access-token != ''` and the install-mode exclusions'
`inputs.mode != 'install'` are read the same way.

The check command is an observable diagnostic contract. After validating the
CLI, coverage file, and LCOV suffix, run
`cs-coverage check --coverage-files "$file"` directly so its native
standard-output and standard-error streams remain intact without emitting
Authorization headers. Put the invocation in an `if` condition; in the failure
branch, capture `$?` as the first command, add the uploaded-base explanation
when the status is `2`, then `exit "$status"`. This preserves every CLI failure
status rather than masking it with diagnostic handling. The behavioural
contract is covered by the
[check-mode tests](../.github/actions/upload-codescene-coverage/tests/test_check_mode.py).

## `upload-codescene-coverage` upload-mode contract

The upload step looks for a record before it calls the CLI, because
`cs-coverage` fails on an empty report. A record is `^SF:` for LCOV and a
`<class` tag, which may break across lines, for every other format. Only `grep`
status 1 means "no records"; a higher status is a read failure and fails the
step.

`cs-coverage` 1.0.101 exits 0 when CodeScene has no project for the repository,
so the step recognizes that case by the message `could not find any project`.
If the wording changes, the step falls back to the CLI's exit status and the
warning is lost, so check the message when updating the pinned CLI. Every other
CLI failure keeps its status. The
[upload-mode tests](../.github/actions/upload-codescene-coverage/tests/test_upload_mode.py)
run the step against a stand-in CLI for each outcome.

## `upload-codescene-coverage` trusted CLI installation

The CodeScene archive manifest is the sole trust anchor for the coverage CLI.
It records the logical version, immutable build identifier, official HTTPS
archive URL, target platform, expected archive members, and SHA-256 digest. The
resolver rejects unreadable or malformed manifests, any version or runner
outside that manifest, absent digests, and caller digest conflicts. The caller
may repeat the digest as an assertion but cannot override it.

For 1.0.101, update the version, build, URL, digest, and focused fixture proof
together. The installer downloads only from `downloads.codescene.io` over TLS,
hashes before it extracts, accepts no traversal, symlink, unexpected, or
missing archive member, and verifies `cs-coverage version` after both cache
restores and fresh installation. Never add a source-build fallback or a moving
`latest` default. The exact version/platform/digest cache key has no restore
prefix. The resolver and extractor contracts live in
[`test_trusted_cli.py`](../.github/actions/upload-codescene-coverage/tests/test_trusted_cli.py).
The retired `installer-checksum` input only fails closed for legacy callers;
use `archive-checksum` to assert the manifest digest.

## `setup-rust` cargo-binstall Pinning

The `setup-rust` action pins `cargo-binstall` by downloading
`install-from-binstall-release.sh` from a tagged cargo-binstall release and
checking the installer script against a fixed SHA-256 digest. Treat the version
tag and checksum as a pair: update both in the same change and keep the
checksum tied to the installer script at that tag.

`BINSTALL_VERSION` must be exported in the install step. The installer script
is executed by a child `bash` process and reads `BINSTALL_VERSION` from its
environment to decide whether to download from `releases/download/<version>/`
or from `releases/latest/download/`. If the value is only a shell variable, the
child process sees it as empty and silently uses `latest`, defeating the pin.

After the installer runs, the action verifies the installed binary with
`cargo-binstall -V` and fails with the actual version in the log if it does not
match the pinned release. Keep that runtime check in sync with
`BINSTALL_VERSION` whenever the pin changes.

### Retrying a download

Run a shell download that may fail for a passing reason through
`.github/scripts/run_with_retries.sh COMMAND [ARGUMENT...]`. It makes up to
three attempts, pausing 2 and then 4 seconds, and returns the last exit status
when all of them fail. The command must be safe to repeat, and a checksum check
belongs after it, not inside it.

Do not use curl's own retry options instead. A `Retry-After` header overrides
`--retry-delay`, so a throttling server could stall the job, and
`--retry-max-time` then makes curl exit 0 without a download
([curl#23838](https://github.com/curl/curl/issues/23838)).

When a retry was needed and worked, the script prints
`metric tool-install.attempts=<n>` to standard error.
[test_download_retries.py](../.github/actions/install-binstall/tests/test_download_retries.py)
runs each step that uses it against a local server that drops connections or
asks for an hour's wait. Add a new caller to that test.

### The `unzip` fallback

The pinned upstream installer unpacks its Windows archive with a bare `unzip`,
which the hosted Windows image's Git Bash lacks. The checksum pins that script,
so `.github/scripts/install_binstall.sh` supplies the command instead:

- The fallback runs only when `unzip` is absent from `PATH`. A host that has
  `unzip` runs the installer unchanged.
- `PATH` is extended for the installer call only, with a temporary directory
  that holds a copy of `.github/scripts/unzip_shim.sh` named `unzip`.
- The shim supports one archive unpacked into the current directory, which is
  the only call the installer makes.
- It tries Windows bsdtar (`System32\tar.exe`, found through `SYSTEMROOT` and
  `cygpath`) first, then `python3` or `python` with `zipfile`. GNU tar is never
  used, because it cannot read a zip.
- A host with none of `unzip`, bsdtar or Python fails the installer step with a
  message naming the archive.

The tests in
[test_install_binstall.py](../.github/actions/install-binstall/tests/test_install_binstall.py)
cover the shim on a `PATH` without `unzip`, a host that keeps its own `unzip`,
and the shim driven directly. Route selection is tested with stubs that do not
depend on the host: a temporary `SYSTEMROOT` with a stub `System32/tar.exe`
selects bsdtar, a `SYSTEMROOT` without it falls back to Python, and neither
fails with a message. No lane yet proves that a real Windows runner selects
`System32\tar.exe`, because the hosted image may already have `unzip`. Keep
this wording consistent with the `unzip` note for `install-whitaker`, which
avoids the command altogether.

## `generate-coverage` whole-workspace test selection

`all-features`, `all-targets`, and `doctests` exist so a repository can make
the coverage job its only test execution instead of running the suite twice.
All three default to off, so a caller that does not set them sees the previous
behaviour exactly.

`feature_selection_args` in
[`run_rust.py`](../.github/actions/generate-coverage/scripts/run_rust.py) is
the single place feature flags are decided, and both the coverage command and
the doc-test command call it. Keep it that way: the precedence rule only holds
if one function owns it. That rule is that `all_features` wins outright. It
supersedes `with_default`, so `--all-features --no-default-features` can never
be emitted, and it is rejected outright alongside a non-empty feature list,
because silently widening a caller's named selection would misreport what ran.

Doc tests are a separate Cargo target kind, so `--all-targets` does not reach
them and `--doc` cannot be combined with it. `run_doctests` therefore issues a
plain `cargo test --doc` after the instrumented run, forwarding the feature and
package selection but not `--all-targets`; it adds `--workspace` only when no
package selector, explicit `--workspace`, or `--all` alias is forwarded. That
run is uninstrumented: it contributes no coverage and exists so a broken doc
test fails the job.

A caller's `RUSTFLAGS` survives into every Cargo invocation because
`_build_cargo_env` starts from a copy of `os.environ` and neither the coverage
overrides nor `_CARGO_COVERAGE_ENV_UNSETS` names that variable. Repositories
running warnings-denied coverage depend on this; the guarantee is asserted in
[`test_generate_coverage_feature_selection.py`](../.github/actions/generate-coverage/tests/test_generate_coverage_feature_selection.py),
which also holds the manifest contract and the rendered cargo commands.

### Rust coverage argument parsing and propagation

The `extra-cargo-args` action input reaches `run_rust.py` as
`INPUT_EXTRA_CARGO_ARGS`. `_resolve_features` prefers a supplied CLI value to
the environment value and parses it once with Python's `shlex.split`. The
resolver is pure: malformed quoting raises `ValueError`, which `_resolve_run`
reports at the command boundary as `::error::` and exit status 2 before Cargo
starts. `_resolve_string_input` distinguishes `None` (no CLI value) from an
explicitly empty string, so `--extra-cargo-args ""` selects no extra arguments
instead of falling back to the environment. The same precedence applies to
`--features`, `--cucumber-rs-features`, and `--cucumber-rs-args`. `shlex.split`
preserves shell-style token grouping, for example
`--features "feature-a feature-b"`; malformed quoting is reported as
`Invalid extra-cargo-args value` and exits with status 2 before Cargo starts.
Feature flags may arrive through the dedicated inputs or through
`extra-cargo-args`; `feature_diagnostics` combines both paths before the
boundary reports them, so `features: fast` with `--all-features` in the extra
arguments is rejected exactly as the dedicated input would be.

`get_cargo_coverage_cmd` builds the Rust command with
`--manifest-path <manifest>` and adds `--workspace` by default, followed by
default-feature and feature flags. It then appends the parsed
`extra_cargo_args` sequence before the coverage format and output-path
arguments. The command omits `--workspace` when the sequence contains a Cargo
package selector (`-p`, `-p<crate>`, `--package`, or `--package=<crate>`),
allowing explicit package selection to replace the default. `--exclude <crate>`
retains `--workspace` because the exclusion refines that selection, unless a
package selector suppresses it; an exclusion does not restore `--workspace`.

Tokens are parsed with Cargo's option/value boundaries before either decision:
a value belonging to `--ignore-filename-regex` (for example `-private`) is not
mistaken for a package selector, and an explicit `--workspace` or its `--all`
alias replaces the default rather than repeating it.

`build-only` compiles through the underlying runner rather than
`cargo llvm-cov`, which cannot accept report-only options.
`compatible_cargo_args` therefore extracts just the Cargo tokens that runner
also accepts: package selection (`-p`, `--package`, `--exclude`), feature flags
(`--features`, `-F`, `--all-features`, `--no-default-features`), an explicit
`--workspace` (which then replaces the default rather than repeating it), and
`--exclude-from-test`, which it maps to Cargo's `--exclude`. Omitted
value-taking options consume their value without forwarding it, so a report
option's value cannot arrive as a feature flag. `get_build_only_cmd` passes the
forwarded tokens on, and `_selects_packages` decides whether the warm-up keeps
its default `--workspace`. The warm-up then compiles the same selection as the
coverage run, and an excluded or unbuildable crate cannot fail only the warm-up
path. `run_doctests` applies the same selection to its separate
`cargo test --doc` invocation, and adds `--workspace` only when no selector was
forwarded, so an opt-in doctest run is scoped too.

When cucumber.rs coverage is requested with `with-cucumber-rs` and a
`cucumber-rs-features` path, `_run_primary_coverage` calls
`_run_optional_cucumber_coverage`, which passes the same parsed sequence to
`run_cucumber_rs_coverage`. That function uses the same command builder before
appending the cucumber test arguments. Extra Cargo arguments consequently apply
to both the regular and cucumber.rs coverage runs; `cucumber-rs-args` is parsed
separately for the command after Cargo's `--` boundary.

### `run_rust.py` boundaries

The script is arranged so that ambient state is read once and every other
function is a function of its arguments.

<!-- markdownlint-disable MD013 -->
| Symbol                                                       | Role                                                                                        |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| `feature_selection_args`                                     | Pure builder. Returns the Cargo feature flags and emits nothing.                            |
| `feature_selection_diagnostics`                              | Pure query. Returns the `(error, warning)` a selection deserves.                            |
| `feature_diagnostics`                                        | Pure query. Combines the dedicated inputs with feature flags from `extra-cargo-args`.       |
| `_resolve_targets`, `_resolve_features`, `_resolve_cucumber` | Pure resolvers: take the raw inputs and an explicit environment mapping, and never report.  |
| `_run_primary_coverage`                                      | Runs primary coverage, delegates optional cucumber coverage, then runs requested doc tests. |
| `_run_optional_cucumber_coverage`                            | Runs cucumber coverage only when enabled with a feature path.                               |
| `run_doctests`                                               | Uninstrumented `cargo test --doc` with the same selection; `--workspace` unless forwarded.  |
| `_resolve_run`                                               | Resolves the records; translates a parse `ValueError` into `::error::` and `typer.Exit(2)`. |
| `_check_features`                                            | The only function that reports the feature diagnostics or raises `typer.Exit(1)`.           |
| `_publish_run`                                               | Produces the report, then publishes its figures to stdout and the Actions output file.      |
| `main`                                                       | Reads `os.environ` once, assembles the records, and delegates resolution and publication.   |
<!-- markdownlint-enable MD013 -->

The command builders (`feature_selection_args`, `feature_selection_diagnostics`,
`feature_diagnostics`, `get_cargo_coverage_cmd`, `compatible_cargo_args`) live
in `_rust_commands.py`; the resolvers live in `_rust_selection.py`. `run_rust`
re-exports both sets so its callers and tests keep one namespace.

`tests/script_loader.py` names the shared `_coverage_test_support._load_module`
helper, so tests load a script with fresh module state through one
implementation. Use it rather than importing a script directly when a test
mutates module state or needs a new module identity.

Keep the split. The precedence rule holds only because one builder owns it and
one boundary reports it, and the resolvers stay testable only while the
environment arrives as an argument rather than through `os.environ`.
`_required_env` and `_env_bool` in `common.py` accept the same optional mapping
for that reason; `_resolve_manifest_path` now requires the mapping rather than
falling back to `os.environ`.

### `windows_standard_streams.py`

`scripts/windows_standard_streams.py` forces UTF-8 on `sys.stdout` and
`sys.stderr` for the Rust step on Windows, where the runner's default code page
can fail to encode Cargo's output. It first tries to reconfigure each stream in
place; when `reconfigure` is unavailable or raises, it falls back to wrapping
the stream's underlying buffer in a UTF-8 `TextIOWrapper`. It flushes and
detaches the original stream before wrapping, and refuses to replace a stream
whose detach succeeded if the wrapper cannot be built.

`RUN_RUST_DEBUG` gates the logging of every failed stream operation, so a
broken stream is diagnosed only when asked for. `run_rust` imports
`_configure_windows_standard_streams_on_windows` and calls it from its
`__main__` entrypoint; the function checks `os.name == "nt"` first and is a
no-op elsewhere. Keeping the call out of module import means importing the
script for tests does not replace the test process's own streams.

## `generate-coverage` and `ratchet-coverage` cargo-llvm-cov installation

Both coverage actions install `cargo-llvm-cov` with the same script,
`scripts/install_cargo_llvm_cov.py`, from the repository's tool manifest
(`.github/tool-manifest.toml`). `CARGO_LLVM_COV_VERSION` in the script names
the manifest entry; the resolver refuses a version the manifest does not list,
so bumping the tool means adding the manifest entry first (every digest from an
independent download, as the manifest's header prescribes) and moving the
constant second.

The script has one pure step and one effectful one:

- **Resolution** (`load_manifest`, `load_resolver`, `resolve_tool`) reads the
  manifest and selects the archive for the runner with the `install-tool`
  resolver (`.github/actions/install-tool/scripts/resolve_tool.py`), using
  `RUNNER_OS` and `RUNNER_ARCH` inside a job and `platform` outside one. It
  returns a `ResolvedTool` or raises `ToolResolutionError` carrying the
  resolver's bounded failure kind; it publishes nothing and never exits the
  process. `resolve_tool` takes both the manifest and the resolver as optional
  arguments, so a caller or a test supplies either without touching the
  filesystem. When neither is given it loads them, and a resolver that is
  missing or raises from its own module body becomes
  `ToolResolutionError(kind="resolver-unavailable")` rather than an `OSError`,
  an `ImportError` or whatever that module body raised.
- **Installation** (`install`) downloads the archive with a 200 MB cap,
  verifies its SHA-256 against the manifest, extracts exactly the manifest's
  `member`, stages it in a temporary directory beside the destination and
  publishes it with a rename, so a concurrent reader never sees a partially
  written executable. Before publishing, it probes the staged binary
  (`probe_version`, the one place a process is spawned to read a version,
  returning a `VersionProbe` value over `absent`, `unrunnable` and `reported`)
  and the pure `installed_at_pinned_version` accepts only a reported line equal
  to `expected_version`. The same probe on the destination decides reuse.

The probe and the decision compose like this:

```python
tool = resolve_tool()  # ResolvedTool(expected_version="cargo-llvm-cov 0.9.0", ...)
probe = probe_version(cargo_bin() / tool.binary, tool.version_args)
# VersionProbe(state="reported", version="cargo-llvm-cov 0.9.0")  -> reuse
# VersionProbe(state="reported", version="cargo-llvm-cov 0.6.24") -> install
# VersionProbe(state="absent", version=None)                     -> install
# VersionProbe(state="unrunnable", version=None)                 -> install
if installed_at_pinned_version(probe, tool.expected_version):
    ...  # reuse
probe.metric_state(tool.expected_version)  # "pinned", "other-version", ...
```

`main` is the command boundary: it turns a `ToolResolutionError` into an exit
status and publishes the `cargo-llvm-cov.resolve`, `.download`,
`.archive-digest` and `.install` metrics, each over a closed set of values, to
the log and the job summary. It appends `CARGO_HOME/bin` to `GITHUB_PATH` so
later steps find the binary.

The behavioural tests live in
`.github/actions/generate-coverage/tests/test_install_cargo_llvm_cov.py`. They
hold the pinned version to the manifest for every runner the resolver knows,
drive `main` end to end against a temporary manifest whose entry points at a
local HTTP server, and cover digest mismatch, a missing member, an oversized
download, a binary reporting another version, and the reuse path. They also
inject a failing resolver, both absent and raising on import, and assert that
resolution reports `resolver-unavailable` while writing nothing, and that
`main` turns it into that metric and exit status. A Hypothesis property holds
that only the exact expected version line counts as installed.

`generate-coverage` no longer provisions `cargo-binstall`: nothing in either
action invokes `cargo binstall`.

## `generate-coverage` cargo-nextest installation

`generate-coverage` installs `cargo-nextest` through
`.github/actions/generate-coverage/scripts/install_cargo_nextest.py`, invoked
by the "Install cargo-nextest" step for Rust or mixed-language runs when
`use-cargo-nextest` is `true`. The script never invokes Cargo or
`cargo-binstall`; a missing or unverifiable official archive is a hard failure
with no fallback.

`CARGO_NEXTEST_VERSION` is 0.9.145, raised from 0.9.120 to stop the
`warning: could not find build script output file at …/build/<hash>/output`
flood that a workspace package with a build script produced under Cargo's new
build-directory layout. Before 0.9.131, nextest replayed a build script's
`cargo::rustc-env` directives by opening `<out_dir>/../output` by hand, which
depends on Cargo's internal build-directory layout; nextest-rs/nextest `#3168`
reads those directives from the structured `build_script_info` in Cargo's own
JSON build messages instead, and only falls back to the raw-file parse for a
nextest archive written by an older release. This action always runs a live
`cargo llvm-cov nextest` build, so it never takes that fallback and the
warnings stop. Both checksum tables were refreshed for the bump: each archive
digest in `CARGO_NEXTEST_RELEASE_ASSETS` is taken from the checksum file the
release itself publishes, and each executable digest in `CARGO_NEXTEST_SHA256`
was computed from the corresponding verified archive.

The script pins the `cargo-nextest` release version in `CARGO_NEXTEST_VERSION`
and resolves the official release target and expected archive and binary
checksums using `_platform_key()`. On Linux, `_platform_key()` calls
`_is_musl()` to choose between `linux-<arch>-gnu` and `linux-<arch>-musl` keys.
Linux x86_64 is split into two keys for this reason:

- `linux-x86_64-gnu` for the `-x86_64-unknown-linux-gnu` archive.
- `linux-x86_64-musl` for the `-x86_64-unknown-linux-musl` archive.

This distinction is intentional because the upstream artefacts are built
against different libc ABIs, and validating against the wrong digest can block
installs even when the same version number is used.

`_is_musl()` wraps libc probing in one place via injectable `ctypes.CDLL`
/symbol lookup and surfaces probe failures through the normal error path, so
orchestrating code consumes a concrete `typer.Exit` from
`_release_for_platform()` and keeps loader details local to the installer.

If an already-resolvable `cargo-nextest` binary (found on `PATH` or in the
Cargo bin directory) already matches the pinned executable digest in
`CARGO_NEXTEST_SHA256`, the script reuses it without downloading anything.
Otherwise it downloads the selected archive directly from the pinned
`nextest-rs/nextest` GitHub release, verifies the archive's SHA-256 against the
pinned digest in `CARGO_NEXTEST_RELEASE_ASSETS`, extracts only the expected
executable into a temporary file, verifies that executable against the pinned
digest in `CARGO_NEXTEST_SHA256`, then replaces the destination atomically.

### Updating the cargo-nextest pin

Bumping the pin means updating four things together, in one commit:

1. `CARGO_NEXTEST_VERSION`.
2. Every archive digest in `CARGO_NEXTEST_RELEASE_ASSETS`, taken from the
   checksum file the release itself publishes. It is published beside the
   archive as `cargo-nextest-<version>-<target>.sha256` -- the archive's
   extension is dropped, so it is not `<archive>.sha256`.
3. Every executable digest in `CARGO_NEXTEST_SHA256`, computed from the
   verified archive.
4. The expectations in
   `.github/actions/generate-coverage/tests/test_install_cargo_nextest_release.py`,
   including its `fixtures/` archive, which is a byte-exact copy of the pinned
   Linux x86_64 GNU release asset.

That test module is what makes a stale pin fail rather than pass. It drives the
real installation path over the checked-in release archive and compares the
result against literals written out in the module, not against
`CARGO_NEXTEST_VERSION`, `CARGO_NEXTEST_RELEASE_ASSETS`, or
`CARGO_NEXTEST_SHA256`. Reading an expected value from the installer would make
the assertions vacuous, because the test could no longer disagree with the code
it is checking; the module asserts that those names appear nowhere in its own
source so a future "simplification" fails there instead of silently disarming
it. It runs in CI as part of the required `python-tests (ubuntu-latest)` check,
since `pytest.ini`'s `testpaths` already covers `.github/actions`.

The archive fixture is excluded from the spelling gate (the gate is
Markdown-scoped) and marked `-text` in `.gitattributes` so a checkout cannot
normalize its bytes.

### `ReleaseAsset` and `emit_metric` boundaries

Two small constructs in `install_cargo_nextest.py` are worth understanding
before changing it:

- `ReleaseAsset` is a `typing.NamedTuple` that pins one release archive's
  `target`, `extension`, and `sha256` digest. Its `filename` property derives
  the official archive filename
  (`cargo-nextest-{CARGO_NEXTEST_VERSION}-{target}.{extension}`) from those
  fields and the module-level `CARGO_NEXTEST_VERSION`, so the filename can
  never drift from the pinned target and extension it was built from.
- `emit_metric()` is the single place that appends a bounded line to
  `$GITHUB_STEP_SUMMARY`. Every metric in the script goes through this one
  function, and it does nothing when `GITHUB_STEP_SUMMARY` is unset, which is
  the case when running the script or its tests outside a GitHub Actions job.

The script emits these `cargo-nextest.` metric names, read from
`install_cargo_nextest.py`:

- `cargo-nextest.download=ok`, `cargo-nextest.download=failed`.
- `cargo-nextest.archive-digest=ok`, `cargo-nextest.archive-digest=mismatch`.
- `cargo-nextest.binary-digest=ok`, `cargo-nextest.binary-digest=mismatch`.
- `cargo-nextest.install=ok`, `cargo-nextest.install=failed`,
  `cargo-nextest.install=reused`.

## `generate-coverage` cargo watchdog, and how it is proved

`generate-coverage` wraps `cargo` in a wall-clock watchdog. The budget comes
from `RUN_RUST_CARGO_WAIT_TIMEOUT` if set, otherwise from the action's
`cargo-wait-timeout` input, otherwise from the action's own default. The
variable wins so that a caller setting one budget at job level keeps it when a
step also passes the input. A blank value in either means "not set" rather than
zero.

Three properties are load bearing for every consumer:

- a `cargo` invocation exceeding the budget is terminated, rather than
  waited out;
- the step then fails, rather than passing with the work unfinished;
- the output `cargo` wrote before the watchdog fired survives, because
  the report is the only thing that makes an overrun actionable.

The termination is judged against both ends of a window, not just the top. A
run shorter than the budget never reached `cargo`; one at least as long as the
fake `cargo`'s sleep waited it out; and one more than fifteen seconds past the
budget fired late rather than on the budget. Without that last bound the only
rejection above the budget is the sleep itself, so a watchdog firing a minute
late against a two-second budget would have read as a pass. Fifteen seconds is
sized from measurement: the invalid cases, which refuse before `cargo` runs and
so measure start-up alone, took 0.6s to 1.2s on a loaded developer host, and
the overrun case took 2.6s to 2.8s against its 2.0s budget.

A budget that is not a finite positive number is refused before `cargo` starts,
naming the setting and the value. Zero is refused rather than read as "no
watchdog": a lane carrying zero would otherwise run unguarded while appearing
to declare a budget.

### The lane

`.github/workflows/test-coverage-watchdog.yml` proves all four in seconds, with
no toolchain. `workflow_scripts/prove_cargo_watchdog.py` builds a fixture crate
and puts a fake `cargo` on `PATH` that announces itself and then sleeps far
longer than the budget, runs the coverage action's `run_rust.py` against it
once for the overrun and once for each class of invalid budget, and checks each
property separately so a partial regression names itself. There are five
invalid classes, so a full proof is six runs.

It is proved here, once, rather than in each consumer. A consumer lane that
deliberately overruns its own job ceiling proves GitHub's cancellation and not
the configured watchdog budget: it passes identically whether that ceiling is
right or wrong, and costs runner minutes on every pull request to say so. What
a consumer asserts instead is the static tier shape, which is what a change to
a consumer can break.

The lane runs on every pull request with no paths filter. A filtered lane falls
silent on the pull request that breaks the watchdog from somewhere the filter
does not name, and a check that reports on some pull requests and not others
cannot become a required check.

`tests/workflows/test_coverage_watchdog_lane.py` holds it to that. Three rules,
each of which a plausible edit would otherwise break silently:

<!-- markdownlint-disable MD013 -->
| Rule                       | What it requires                                                                                                                                                                                   |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The proof runs             | Some step's only command executes `workflow_scripts/prove_cargo_watchdog.py` unconditionally, directly or through `uv run`, with `--runner .github/actions/generate-coverage/scripts/run_rust.py`. |
| The lane is unfiltered     | The `pull_request` trigger declares none of `paths`, `paths-ignore`, `branches`, `branches-ignore` or `types`.                                                                                     |
| The expression is one line | Every job's `runs-on`, read as written, parses without a line break.                                                                                                                               |
<!-- markdownlint-enable MD013 -->

The first is asserted as an executed command rather than as the step's name or
as a substring of its script. A step reading `echo <proof> --runner <runner>`
exits zero, proves nothing, and satisfies any check that looks for the path
anywhere in the text, so the run block is split where bash separates commands
and each fragment is read as a command line. Only an unquoted, unescaped `;` or
line break outside a comment separates; `printf 'x; <proof>; y'` prints a
string, and a line ending in `&&`, `||` or `|` runs on into the next. The
command position is then matched against an allowlist: the script itself,
`uv run` or `uv run --script`, each followed by the script's path. A list of
commands that do not execute their argument would never be complete, since
`true <proof> --runner <runner>` also exits zero and runs nothing. The
invocation must also be unconditional. A command behind a control keyword such
as `if false; then` is refused, and so is one negated with `!`, one after `&&`
or `||`, or one feeding a pipe. Each of those either might not run or would
hide the proof's exit status from the step. Finally, the proof must be the
step's only command. `set +e`, the proof, then `true` runs the proof and
reports success whatever it found, and refusing every other command is the
allowlist form of that rule: listing the commands that can mask a failure is
the denylist this contract avoids.

The second refuses branch filters as firmly as path ones. `branches: [main]` on
a `pull_request` trigger matches the base branch, so a pull request against any
other base would never run the proof, and a check reporting on some pull
requests and not others cannot be required. `types` is refused as well: its
default of `opened`, `synchronize` and `reopened` is what makes the lane a
pre-merge check, and `types: [closed]` runs the proof only once the pull
request is finished with. A trigger value that is neither absent nor a mapping,
such as `pull_request: [opened]`, is refused outright: a reader treating it as
"no filters" would report the lane unfiltered while it was filtered hard.

The third reads the raw declaration rather than the parsed value: a folded
scalar whose continuation is indented more deeply keeps its line break, putting
a newline inside the expression, and GitHub evaluates it anyway, so a green run
is not evidence.

The workflow file is read in exactly one place, and a file that cannot be read
or parsed fails there, naming the file. Duplicate mapping keys fail there too.
PyYAML otherwise keeps the last of two `runs-on` or `on` keys without saying
anything. Every rule gets the result of that read as an argument instead of
fetching a fixed path itself, and the `job_name` cases are generated at
collection, so importing the module reads nothing.
`tests/workflows/test_coverage_watchdog_readers.py` runs those readers against
synthetic workflows.

## `stage-release-artefacts` Action Architecture

### Staging Pipeline

The `stage-release-artefacts` action is implemented by
`.github/actions/stage-release-artefacts/scripts/stage.py`, which loads a TOML
configuration and delegates staging to `stage_common.pipeline.stage_artefacts`.
The pipeline renders configured source and destination templates, copies each
matched artefact into the staging directory, writes checksum sidecar files, and
returns a `StageResult`. The CLI owns infrastructure concerns: it reads
`GITHUB_WORKSPACE` and `GITHUB_OUTPUT`, emits GitHub Actions warning
annotations for skipped optional artefacts, and writes workflow outputs.

The supported staging interface is `stage_artefacts(config, ...)`, which
returns a `StageResult`; the former `StagedArtefact` type and
`_iter_staged_artefacts` helper have been removed. The
`_binstall_template_context(metadata, base_context)` function is an internal
template-building helper, not a public staging API.

`stage_common.config.load_config` requires callers to pass the workspace
explicitly via `workspace=...`; it no longer reads `GITHUB_WORKSPACE` itself.
This keeps configuration loading independent from the process environment. The
CLI remains responsible for resolving `GITHUB_WORKSPACE` with
`require_env_path` and injecting that path into `load_config` before staging
(issue `#266`).

`_collect_artefacts` owns the collection phase. It iterates over the configured
artefacts, records the staged paths, builds the map of named outputs, and
collects checksums keyed by staged relative path. `stage_artefacts` validates
reserved output names, resolves optional PowerShell sidecar metadata, logs
start and completion records with counts and elapsed time, and returns a
`StageResult` without writing `GITHUB_OUTPUT`.

### Output Data

`stage_common.output.StagingOutputData` is the parameter object passed to
`prepare_output_data`. It keeps the output formatter explicit without growing
the function argument list. The object contains the staging directory, staged
paths, named output paths, checksum map, and the optional `powershell_help_dir`.
`prepare_output_data` serializes path values with `Path.as_posix()` so
workflow outputs use forward slashes consistently across platforms.

The CLI converts `StageResult` into `StagingOutputData` immediately before
calling `write_github_output`. Tests that assert output-file structure redact
absolute staging paths before snapshot comparison so path-sensitive output
remains deterministic across runners.

### PowerShell Help Directory

`_resolve_powershell_help_dir` only exports a PowerShell module directory when
`ps-module-name` names a single direct child of the staging directory and at
least one staged file exists below that directory. Empty names, `"."`, `".."`
and names containing path separators return `None`. The resolved module
directory must also have `staging_dir.resolve()` as its parent, which prevents
parent-directory traversal and nested module paths from being exported. The
pipeline logs the reason a PowerShell directory was not exported, including
empty input, invalid module names, and missing staged files below the module
directory.

The action metadata and README document the public `ps-module-name` input and
`powershell_help_dir` output. Keep that public contract in sync with the
internal rules above whenever changing PowerShell sidecar staging.

### Observability

Each staging run has a correlation ID (`corr_id`) generated by `stage.py` for
CLI execution or by `stage_common.pipeline.stage_artefacts` for direct callers.
Pipeline INFO, WARNING, and DEBUG records include that `corr_id` so start,
per-artefact, PowerShell-resolution and failure records can be grouped in CI
logs.

The staging pipeline emits INFO records when staging starts and completes. The
start record includes the target, artefact count, staging directory and
`ps_module_name`; the completion record includes staged, skipped, checksum and
output counts, elapsed time in `elapsed_ms`, and the resolved
`powershell_help_dir` value. PowerShell resolution emits INFO records for empty
names, rejected module names, missing files below the requested module
directory, and successful resolution.

Skipped optional artefacts are surfaced as WARNING-level GitHub annotations by
`stage.py`, keeping optional sidecar misses visible in workflow logs without
turning them into failures.

DEBUG records cover each resolved staged artefact, including source path,
destination path and checksum digest, plus the PowerShell module-directory
existence checks. `stage.py` logs exceptions with the same `corr_id` before
emitting the GitHub Actions `::error` annotation. Use pytest's log options to
enable DEBUG output during local investigation or CI repro jobs:

```bash
pytest -o log_cli=true --log-level=DEBUG
```

## Workflow Test Harness (`tests/workflows/conftest.py`)

### Runtime Probing

The workflow test harness determines whether `act` and a compatible container
runtime are available before running tests. The probe result is represented by:

<!-- markdownlint-disable MD013 -->
| Symbol                    | Type                             | Role                                                                                       |
| ------------------------- | -------------------------------- | ------------------------------------------------------------------------------------------ |
| `ActRuntimeStatus`        | frozen dataclass                 | Holds `available: bool`, `reason: str`, `env: dict[str, str]`.                             |
| `_probe_act_runtime`      | `(environ?) -> ActRuntimeStatus` | Execute a fresh probe against the given environment mapping (defaults to `os.environ`).    |
| `_get_act_runtime_status` | `() -> ActRuntimeStatus`         | Return the cached probe result, performing the probe on first call.                        |
| `_act_command`            | `(environ?) -> str`              | Return the act executable path from the `ACT` environment variable, defaulting to `"act"`. |
<!-- markdownlint-enable MD013 -->

`_get_act_runtime_status` is decorated with `@functools.cache` so the probe
runs at most once per process. Tests that need to observe a different runtime
environment must call `_probe_act_runtime(environ)` directly with an explicit
mapping, bypassing the cache.

`ActRuntimeStatus.env` carries any additional environment variables that must
be injected into the `act` subprocess - currently used to forward `DOCKER_HOST`
when a healthy Podman socket is discovered automatically.

### The fixture container: image, environment and mounts

Each fixture runs in a container act starts from
`catthehacker/ubuntu:rust-latest`. The image is the `rust-` one deliberately:
`install-whitaker` verifies its extracted `cargo-dylint` by running
`cargo dylint --version`, and the plain `act-latest` image ships no cargo, so
that probe fails and the action aborts with "the repository install failed
verification" without exercising anything. `_ACT_IMAGE` names it once, and
`_platform_images` builds one `-P` entry per label in `_LINUX_PLATFORMS`, so
the image map and the label vocabulary are read from the same set and a label
cannot be added to one without the other.

The container's environment is built by `_build_container_env(config, run_env)`
from three sources, in precedence order: the lane's defaults, the case's own
`container_env`, and the host variables the fixture forwards. Only
`UV_PROJECT_ENVIRONMENT` is forwarded, because it is a host variable the case
needs to see; a case that names it itself is not overruled, so the forwarding
is a fallback rather than a merge in the other direction.

`RUSTUP_PERMIT_COPY_RENAME=1` is the one lane default, and it is a workaround
for an artefact of the image under act rather than for anything these actions
do. `rust-latest` bakes its toolchain into `/usr/share/rust/.rustup`, which
under act is a lower layer of the container's overlay filesystem. When upstream
stable is newer than the one the image was built with (as it is whenever the
rolling tag lags a release), the nested
`actions-rust-lang/setup-rust-toolchain` updates that toolchain in place, and
rustup's swap of the old toolchain's directories is a rename across overlay
layers. Overlayfs refuses it with `Invalid cross-device link (os error 18)` and
the install rolls back, so `setup-rust` fails for a reason the image never has
on a real runner, where the toolchain sits in one writable layer. The variable
is rustup's own opt-in to copy-and-delete instead of rename. It is harmless
when the baked toolchain is already current, because rustup then never takes
the rename path, and a case may still override it with an explicit value.

A linked worktree is the second boundary. act bind-mounts the checkout at the
path it occupies on the host, so a `.git` that points outside that path cannot
be followed from inside the container. A linked worktree's `.git` is exactly
that: a file pointing at `<object store>/worktrees/<name>`, which git inside
the container reports as `fatal: not a git repository: (null)`. When
`_git_common_dir_mount` resolves such a pointer, the object store is mounted
back at the path the pointer names, read-only: the container may read the
object store and must not write it, and the repository root is already
bind-mounted read-write as the only mount a case may change. The ordinary
checkout needs none of this, because its `.git` directory is inside the bind
mount already, and the resolver returns nothing rather than asking act to mount
the host's whole filesystem. A worktree whose support is not needed (the
`_git_common_dir` probe timing out, say) degrades to running act without the
mount rather than failing a case over it.

### The runner-label classifier, and the image guard

`-P` takes one image per runner label, and act prints
`Skipping unsupported platform` with a successful exit for a job whose label it
has none for. That is the failure mode this harness exists to make impossible:
no step runs, every log assertion finds nothing, and the case fails somewhere
far from the cause, or passes without testing anything. Two readers decide
whether a job can be given an image, and one guard applies that decision before
act is invoked.

`_labels_named_by` returns the labels a `runs-on` expression can reach, in the
order written, by scanning its quoted strings and keeping those the vocabulary
knows. A quoted string that is not in the vocabulary is read as a value the
expression compares against, not as a runner: `github.event_name == 'schedule'`
quotes the event name, and reading it as a label would have the guard judge a
job by a runner it never runs on. Both vocabularies are read, not just the
Linux one, because a non-Linux label is exactly what act has no image for and
what the caller has to be told about.

The vocabularies are `RECOGNIZED_LINUX_LABELS` and `RECOGNIZED_OTHER_LABELS` in
`tests/workflows/_workflow_policy.py`. They are exact tokens rather than
prefixes, so an unmeasured shape is refused instead of being classified by its
name: `ubicloud-standard-2-ubuntu-2404` is not accepted as a hosted runner for
containing `ubuntu`. The image map is `_LINUX_PLATFORMS`, read from
`RECOGNIZED_LINUX_LABELS` rather than written out, so a fixture moved to a
label missing from the map is a fixture that would run nowhere and still pass.

`_resolves_to_one_platform` accepts a job only when act can be given one image
for it, and it accepts three shapes. A plain label is accepted when it is a
Linux label. A whole-string `${{ matrix.<key> }}` reference is followed into
the job's `include` legs and accepted only when the distinct labels those legs
offer are exactly `{UBICLOUD_LINUX}` — a leg naming no label is dropped rather
than counted. Anything else that is a string is read for the labels it names,
and accepted when it names at least one and every one of them is a Linux label;
that is the shape a `||` chain of Linux labels takes, and the reason the check
is written over the named set rather than as a single-label test. Everything
else is refused, including any expression naming a non-Linux label beside a
Linux one, because act would run the Linux arm and skip the other and the same
case would then mean two things.

The Linux-label set is `_LINUX_PLATFORMS`, which is read from
`RECOGNIZED_LINUX_LABELS`, and the one matrix label is `UBICLOUD_LINUX`. Both
labels live in the same vocabulary today, so the second and third shapes
overlap in what they currently accept; the code paths are separate because a
matrix binding is followed into its legs rather than read as text, and the two
would diverge as soon as the image map grew a label the matrix rule did not
follow.

`_require_an_image_for(workflow, job_id)` is the guard that applies this before
act is given anything, and it fails closed. A job it cannot find in the
workflow raises `TypeError` rather than skipping: a listed job renamed out of
existence would otherwise run nothing and report success. A job that runs on a
label no image can be mapped to raises `ValueError` naming the job. A job that
only calls a reusable workflow has no `runs-on` of its own, so the callee's
jobs are the ones judged, since those are the jobs act runs.

The matrix rule is deliberately narrow. Every matrix job in this repository is
a listed ceiling contract the suite reads from the workflow text, so refusing
all of them costs the harness nothing. Widening it needs a way to give act an
image for each label a case can actually reach, not just for the ones this
repository writes today.

### `ActionContext.github_repository`, and what it is not

`composite_fragments.py` resolves the expression subset a composite action's
Bash fragments use, and `ActionContext` holds the context they resolve against.
`github_repository` was added to it for a manifest that declares the repository
it runs in as a step `env` and then reads `github.repository`.

Its default is the empty string, and that is a property of this harness rather
than of GitHub's own context. On a real runner `github.repository` is a context
value the runner supplies; a step `env` declaration does not decide whether it
exists, and the two are not the same thing. The field exists so a test can
supply a repository name when a manifest expects one, and the empty default is
simply what an unconfigured `ActionContext.github_repository` resolves to — a
manifest that reads it without declaring a name gets a string the harness made
empty, not a stand-in for a runner's value.

### `ActionContext.github_event_name` and `github_ref`, and what they are not

`github_event_name` and `github_ref` stand in for the runner's
`github.event_name` and `github.ref` expressions. Both default to the empty
string, for the same reason `github_repository` does: the harness supplies
values a test chooses, rather than reproducing GitHub's context. A manifest
that reads either expression needs the test to supply it; an unconfigured field
resolves to the empty string.

### Deciding whether a command is runnable

`_act_command` may name a bare command or a path, and the probe answers the two
differently. A bare name is resolved through `PATH` by `shutil.which`; a name
carrying a directory is checked directly, because a path the caller wrote out
is not on `PATH` and `which` would report it missing.

<!-- markdownlint-disable MD013 -->
| Symbol                         | Type                                       | Role                                                                                        |
| ------------------------------ | ------------------------------------------ | ------------------------------------------------------------------------------------------- |
| `_command_available`           | `(str, *, environ?) -> bool`               | Resolve a bare name through `PATH`, and check a path-bearing name as a file.                |
| `_is_executable_file`          | `(Path, *, on_windows?, environ?) -> bool` | Answer whether the operating system would run the file, by permission bit or by suffix.     |
| `_windows_executable_suffixes` | `(environ?) -> frozenset[str]`             | Read `PATHEXT` into lower-cased suffixes, falling back to `.COM;.EXE;.BAT;.CMD` when unset. |
<!-- markdownlint-enable MD013 -->

Windows has no execute permission bit, so `os.access(path, os.X_OK)` answers
`True` for every readable file there and would call a text file runnable.
Executability is carried by the suffix instead, which is what `PATHEXT`
enumerates.

`PATHEXT` is the list Windows searches, not the list of files a caller can
spawn, so the interpreted entries are filtered out: `.ps1`, `.vbs`, `.vbe`,
`.js`, `.jse`, `.wsf`, `.wsh`, `.msc`, `.cpl` and `.py` (a `PATHEXT` may list
`.PY` when Python's launcher is installed). Windows runs those by handing them
to an interpreter, and `_run_act` does not: it passes the resolved path
straight to `plumbum.local[...]`, which spawns it as a process and selects
neither `powershell` nor `wscript`. A `.ps1` accepted by the availability check
would therefore fail at process creation, reporting the file rather than the
probe. Filtering them keeps the check's answer and the caller's behaviour the
same thing. `PATHEXT` is separated by semicolons on Windows whatever
`os.pathsep` says on the host reading it, so the separator is written out
rather than borrowed from the platform, and the tests pin `PATHEXT` rather than
inheriting it so the outcome does not depend on the developer's shell.

### Running the lane from the Makefile

`make test-act` runs the act fixtures by themselves; `make test WITH_ACT=1`
runs them first and then the ordinary suite. The lane is opt-in in both
directions, and the two directions are separate variables so neither can be
inherited into the other run by accident.

| Variable             | Role                                                                                                                             |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `ACT_WORKFLOW_TESTS` | The canonical pytest-side gate. Truthy values are `1`, `true`, `TRUE`, `True`, `yes`, `YES`, `Yes`, `on`, `ON`, `On`.            |
| `WITH_ACT`           | Make-side alias for the same opt-in, so the lane can be asked for by what it is: `make test WITH_ACT=1`.                         |
| `ACT`                | The act binary the lane invokes. Defaults to `act` on `PATH`, or the first of `~/go/bin/act` and `~/.local/bin/act` that exists. |

Three behaviours are worth knowing before changing the gate:

- **The plain suite asserts the gate off, it does not merely leave it unset.**
  `test` carries `override ACT_WORKFLOW_TESTS := 0`, so a command-line
  `make test ACT_WORKFLOW_TESTS=1` cannot leak the opt-in into the default run.
  That is a `WITH_ACT=1` request and nothing else.
- **The lane asserts the gate on.** `test-act` carries
  `override ACT_WORKFLOW_TESTS := 1` and `export ACT := $(ACT)`, so a
  command-line `ACT_WORKFLOW_TESTS=0` cannot turn the lane's own gate off and
  leave it exiting successfully without running anything.
- **The gate lives on the target, never on the recipe line.** An inline
  `VAR=value` prefix makes make run that line through a shell, and on Windows
  the shell consumes the backslashes in a `UV=C:\...` path, so the binary is
  not found. A bare `$(UV)` line takes make's direct-exec path instead. Make
  3.81 — what macOS ships as `/usr/bin/make` — cannot parse `export` and
  `override` together on one target line, which is why `export` is a global
  directive and `override` stays on the target.

`tests/workflows/test_makefile_act_lane_runs_once.py` holds all four shapes to
that, and `tests/workflows/test_doctest_target.py` runs the real `make test`
against a stub `uv` to confirm the doctest tier still precedes the suite.

### Skip Markers

<!-- markdownlint-disable MD013 -->
| Marker                       | Condition                                                                                                                                        |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `skip_unless_act`            | Skip when `_get_act_runtime_status().available` is `False` **and** the lane was not requested; fail instead when `ACT_WORKFLOW_TESTS` is truthy. |
| `skip_unless_workflow_tests` | Skip when `ACT_WORKFLOW_TESTS` is not set to a truthy value.                                                                                     |
<!-- markdownlint-enable MD013 -->

The two arms of `skip_unless_act` are deliberate. Skipping is right in the
plain suite, which collects these modules on machines that have no container
runtime and must not fail there. It is wrong once the lane is requested,
because a skipped case reports success for a run that executed nothing: the
lane would exit zero having run none of the fixtures it exists to run. That is
the failure `ci.yml`'s `act-workflows` would otherwise carry, and it is the
same shape as the runner-label drift `test_ci_step_platforms.py` refuses —
green, and proving nothing.

### Parsing workflows

The workflow contracts parse through `load_workflow` in
`tests/workflows/workflow_yaml.py`, and `workflow_documents` calls it for every
file it enumerates. Its loader is a `SafeLoader` that refuses a mapping
declaring one key twice. PyYAML keeps the last of two identical keys and says
nothing, so a job declaring `runs-on` twice parses into a document that dropped
the first value, and a placement contract then judges a runner GitHub never
schedules. GitHub rejects the duplicate, so the contracts refuse it too. Both a
duplicate and invalid YAML raise `ValueError` naming the file, which the
parser's own error does not.

The same module is the contracts' filesystem boundary. `workflow_paths` lists a
directory with `iterdir`, since `glob` returns nothing for a directory it
cannot read and every contract over the result would then pass, and it compares
extensions without case so a `.YML` file is not skipped. `read_workflow_text`
reads a file. Each raises `ValueError` naming the path, so a missing directory,
an unreadable file, invalid YAML and a duplicate key reach the caller as one
documented error. The main-owned coverage contract's fixture turns that error
into a failure carrying the message.

New workflow contracts parse through `load_workflow` or `workflow_documents`
rather than calling `yaml.safe_load` themselves; the uploader's own workflow
tests load the module by path to do so.

## Mutation-Testing Reusable Workflows

Two reusable workflows provide scheduled, informational mutation testing for
callers: `.github/workflows/mutation-cargo.yml` (Rust,
[cargo-mutants](https://mutants.rs/)) and
`.github/workflows/mutation-mutmut.yml` (Python,
[mutmut](https://mutmut.readthedocs.io/)). Caller-facing usage lives in
[mutation-cargo-workflow.md](mutation-cargo-workflow.md) and
[mutation-mutmut-workflow.md](mutation-mutmut-workflow.md); design history,
empirical findings, and decisions live in the
[execplan](execplans/add-mutation-testing-workflows.md).

Internals for maintainers:

- A caller's linker needs are inputs, not caller-side `apt-get` lines.
  `mutation-cargo.yml` declares `install-mold` and `install-clang-lld`, each a
  string defaulting to `'false'` because the `setup-rust` inputs they feed
  accept only the strings `true` and `false`, and forwards each to its
  `Setup Rust` step. `install-clang-lld` installs `clang` and `lld` on Linux
  and skips with a notice elsewhere; neither input sets a linker flag.
  `workflow_scripts/tests/test_mutation_cargo_install_mold.py` and
  `test_mutation_cargo_install_clang_lld.py` assert that each input is declared
  with its default and forwarded to the step.
- `install-mdtablefix` defaults to `'false'`; when enabled, its version defaults
  to `0.6.1` and the workflow calls the trusted shared composite action by full
  commit SHA after `Setup Rust` and before caller `setup-commands`. The
  optional SHA-256 input replaces the release-published checksum. The
  `test_mutation_cargo_install_mdtablefix.py` contract checks the inputs and
  ordering, while `tests/workflows/test_mutation_workflows.py` exercises the
  opt-in, opt-out and input-failure paths under `act`.
- `install-makeutil` is a mutmut-workflow boolean defaulting to `false`. The
  workflow owns the `mutants` job, so no caller job can put a binary on its
  `PATH`; when the input is set, `Install makeutil` runs the pinned
  `install-makeutil` composite action after change detection and before
  `Validate mutation environment`, whose command phase must resolve the parser
  the baseline uses, and before `Run mutation testing`. The step is gated on
  `inputs.install-makeutil && steps.detect.outputs.has_changes == 'true'`, so a
  caller that did not opt in, or a quiet day, installs nothing. Preflight still
  only checks prerequisites; this install is what supplies the job's `PATH`.
- `prepare-environment` is a mutmut-workflow boolean defaulting to `false`. It
  runs `Prepare mutation library path` after change detection, before
  `Validate mutation environment` and before the run, with the same
  `has_changes` gate. The step builds a library under
  `$RUNNER_TEMP/mutation-libraries`, outside the checkout, because mutmut
  copies the working tree and a project-relative environment would be copied
  into `mutants/`. It runs `uv sync --no-install-project`, passing `--locked`
  only when the caller committed a `uv.lock`, then installs
  `mutmut==<mutmut-version>` into that directory with `uv pip install` and
  `--python`, and appends its `site-packages` to `PYTHONPATH` in `GITHUB_ENV`
  so every later step and every nested process the baseline spawns resolves the
  pinned mutmut. `--no-install-project` keeps an unmutated copy of the package
  under test out of the directory, so it cannot shadow the sandbox. It
  deliberately does not export `UV_PROJECT_ENVIRONMENT`: a caller suite that
  runs `uv venv --clear` or `uv sync` would honour it and prune the
  pip-installed mutmut, whereas a `PYTHONPATH` entry is untouched.
- `workflow_scripts/tests/test_mutation_workflow_prerequisites.py` is the
  contract for both inputs. It pins each declaration, its default, its ordering
  and its gate, and executes the `Prepare mutation library path` body under
  `bash` with a stub `uv` to check the sync argv, the `--locked` choice, the
  `site-packages` lookup, the `PYTHONPATH` publication and the absence of
  `UV_PROJECT_ENVIRONMENT`.
- `submodules` is a string defaulting to `'false'`, because
  `actions/checkout` accepts `true`, `false` or `recursive`; the `detect` and
  `mutants` caller checkouts forward it verbatim. It lets a caller whose build
  graph includes a git submodule populate it before the unmutated baseline
  builds. Submodules remain bound to the caller's `github.token`; a private
  secondary repository needs its own checkout and credentials.
  `workflow_scripts/tests/test_mutation_workflow_submodules.py` pins the input
  declaration and both caller checkouts (job set, `actions/checkout` identity,
  forwarded expression); that shape contract, not the act case, is the
  forwarding evidence. `tests/workflows/test_mutation_workflows.py` exercises
  only the workflow-call boundary under `act`. Act bind-mounts the checkout, so
  it cannot clone a real submodule; the populated submodule and the baseline
  build remain a caller-canary check. `test_mutation_workflow_shape.py` keeps
  only the workflow-source relocation contract.
- The workflow shape contracts are split by responsibility over the shared
  `workflow_scripts/tests/_mutation_workflow_test_support.py` parser:
  `test_mutation_workflow_shape.py` covers workflow-source relocation,
  `test_mutation_workflow_preflight.py` the environment preflight wiring and
  `allow-no-mutants`, `test_mutation_workflow_setup_rust_pin.py` the Setup Rust
  pin, `test_mutation_workflow_submodules.py` the caller checkout input, and
  `test_mutation_workflow_cargo_mutants_install.py` the `--locked` install
  contract. New workflow contracts parse through
  `tests/workflows/workflow_yaml.py` (`load_workflow`), which refuses duplicate
  keys, rather than `yaml.safe_load`.
- All non-trivial logic lives in `workflow_scripts/` helper scripts
  (Cyclopts, `INPUT_*` environment configuration, plumbum):
  `mutation_detect_changes.py` (change-detection guard and shard-matrix
  construction, shared by both workflows), `mutation_run_cargo.py` (the runner
  and its informative exit-code contract, where 0/2/3 succeed and other codes
  fail the step), `mutation_cargo_invocation.py` (the plain `MutantsInvocation`
  value and its tuple and shard invariants, using only the standard library),
  `mutation_cargo_command.py` (`build_arguments` and `cargo_command`, which
  encode target values and construct the bound Cargo child environment),
  `mutation_cargo_context.py` (the provider protocol and immutable lookup,
  directory and prepared-command values), `mutation_cargo_cli.py` (Cyclopts
  options and `INPUT_*` bindings translated into explicit target values),
  `mutation_cargo_outcome.py` (immutable execution results and pure outcome
  decisions), `mutation_cargo_inventory.py` (injectable inventory acquisition
  with explicit failure observations), `mutation_cargo_reporting.py` (ordered
  events and GitHub annotations), `mutation_summarize_cargo.py` (merges shard
  `outcomes.json` artefacts and renders the job summary), and
  `mutation_run_mutmut.py` (module-glob scoping, results parsing, and summary
  in one pass — mutmut has no shard support).
- Python callers pass target settings as the frozen `MutantsInvocation` value:

  ```python
  from workflow_scripts.mutation_run_cargo import MutantsInvocation, main

  main(
      invocation=MutantsInvocation(
          files=("src/lib.rs",),
          exclude_globs=("tests/*",),
          extra_args=("--all-features",),
          target_dir="crate",
      ),
      rustflags="-D warnings",
      allow_no_mutants=True,
  )
  ```

  `MutantsInvocation` and its shard errors are defined in
  `mutation_cargo_invocation.py`, which imports only the standard library. The
  command adapter re-exports these types, and the runner preserves its existing
  `MutantsInvocation` import path. Importing the domain module loads neither
  Plumbum nor Cyclopts. The value has plain typed fields. `files`,
  `exclude_globs` and `extra_args` are tuples of strings, and `main` and
  `report_outcome` take `allow_no_mutants` as a Boolean. Passing a string to a
  tuple field raises `TypeError` during construction. `main` rejects a
  non-Boolean allowance with `TypeError` before tool lookup. `report_outcome`
  validates the allowance when called and raises `TypeError` for a non-Boolean
  value. In the runner, this call follows child execution. The Python API does
  not adapt the former string values. Update direct callers to supply tuples
  and a Boolean. Construction raises `InvalidShardCountError` when
  `shard_count < 1` and `InvalidShardIndexError` when `shard` is outside
  `0 <= shard < shard_count`; both are `ValueError` subclasses. CLI/environment
  metadata belongs to the adapter, which constructs the same value before
  calling `main`. It splits `INPUT_FILES` on whitespace, splits
  `INPUT_EXCLUDE_GLOBS` on commas while trimming and dropping empty entries,
  and parses `INPUT_EXTRA_ARGS` with `shlex.split`. Only a trimmed,
  case-insensitive `true` makes `INPUT_ALLOW_NO_MUTANTS` true. The workflow
  adapter maps shard exceptions to the existing diagnostics and exits with
  status 1 before any tool lookup.

  `build_arguments(invocation)` constructs the ordered Cargo argument list;
  `cargo_command(provider, arguments, rustflags)` binds that list to Cargo
  resolved through the injected provider. Concrete Cargo commands may carry
  prebound arguments, environment values and a working directory. Both
  inheritance and replacement modes retain those bindings. In replacement mode,
  the retained environment applies to the `env -u` launcher before its literal
  Rustflags assignment, so even prebound encoded flags are removed. Compound
  pipelines and redirections are unsupported for replacement and raise
  `TypeError`; inheritance keeps the original command binding. The runner
  retains all nine flat CLI options and their existing `INPUT_*` environment
  names. Empty Rustflags bind Cargo directly, preserving both inherited flag
  variables. Nonempty Rustflags become one literal `RUSTFLAGS` assignment
  through `env -u`, which removes `CARGO_ENCODED_RUSTFLAGS` for that child
  only. No shell parses the replacement, and unrelated environment variables
  remain inherited. CR, LF and NUL are rejected before any tool lookup. The
  runner emits `mutation_cargo_rustflags_mode=inherited`, `override` or
  `invalid` through the existing `emit` seam without printing any flag
  contents; command, inventory, exit-code and outcome events retain their
  contracts.

  `main(..., provider=local)` accepts the narrow `CommandProvider` lookup
  interface or a `CargoContext(provider, path)` value pairing lookup with an
  absolute fallback directory. `_run_invocation` resolves commands through that
  dependency and reads inventory only after exit status zero. Relative crate
  and output paths resolve against the already-bound Cargo command's working
  directory, including the outermost explicit working-directory binding.
  Absolute output paths remain absolute, and inventory lookup does not resolve
  Cargo a second time. The execution boundary captures
  `default_working_directory()` once for a plain provider. Python callers
  supply an explicit absolute directory with
  `main(..., provider=CargoContext(provider, path))`. The context rejects
  relative directories before executable lookup. `prepare_cargo_command`
  requires that absolute `base_directory`, returns the command and its
  `working_directory` together, and binds the actual command to that directory.
  Explicit Cargo bindings take precedence over the fallback. Relative bindings
  resolve from the explicit base. Plumbum traversal reads no ambient directory.
  `execute_cargo_command` runs that prepared child in the foreground, and
  `acquire_inventory` skips the file query after a nonzero tool exit. A missing
  executable emits a bounded authored error and exits with status 1 before
  execution or inventory acquisition. Its search path and exception arguments
  never appear in the diagnostic. `read_inventory(path, reader=...)` accepts
  the resolved file path and an injectable text reader. It returns
  `InventoryRead` with a count or an `InventoryFailure` reason (`MISSING`,
  `UNREADABLE`, `MALFORMED` or `NON_LIST`) and the failure diagnostic. Queries
  emit no events. Python callers that only need `int | None` use
  `read_inventory_count_or_unknown(output_dir)`. This explicit
  filesystem-reader name replaces `count_enumerated_mutants`; the old alias is
  removed. Follow the
  [Python migration guide](migrating-to-mutation-cargo-rustflags.md). Execution
  deliberately treats every failed observation as unknown and retains the
  existing warning and event contract. The immutable
  `MutationResult(code, enumerated, sharded)` carries those observations into
  `mutation_cargo_outcome.decide_outcome`, a pure decision over explicit
  values. The existing `interpret_exit_code` and `classify_empty_run` names
  remain re-exported by the runner, and classification no longer emits
  annotations. The reporting companion renders that final decision, and the
  runner owns only the resulting exit boundary.

  `mutation_cargo_cli.create_app(main)` constructs the registered Cyclopts
  application. The runner continues to export a registered `app`, because
  direct Python callers invoke `app([...])` after import. CLI construction and
  registration belong to the adapter factory. Keeping this import facade
  preserves the same application contract as executable script and module
  entrypoints, without requiring callers to register commands themselves.

  Direct callers of `report_outcome` now pass
  `result=MutationResult(code, enumerated, sharded)`, `output_dir`, and
  `allow_no_mutants`. It emits the exit event, inventory status and
  annotations, then the outcome, raising `SystemExit` only at that reporting
  edge. Its optional `inventory` argument carries the acquired failure reason.
  `output_dir` remains the diagnostic fallback for compatible direct calls
  without an observation, with no hidden inventory read. Update callers that
  relied on `classify_empty_run` for annotations to call `report_outcome` after
  classification. The
  [migration guide](migrating-to-mutation-cargo-rustflags.md) covers workflow
  adoption and the direct Python API changes.

- Mutmut change-file scoping uses `MutmutScope` and
  `files_to_module_globs(files, prefix_strip, scope)` to turn eligible changed
  Python paths into de-duplicated module globs. Read filters from
  `[tool.mutmut]` in `pyproject.toml`, falling back to `[mutmut]` in
  `setup.cfg` only when the TOML table is absent. The TOML tables must have
  their expected table shape, and each path filter must be a string or an array
  of strings. Require non-empty `source_paths`; let `only_mutate` narrow that
  scope and `do_not_mutate` exclude paths. Patterns match normalized paths,
  with plain directory patterns including descendants; matching a basename
  alone is insufficient. Test-like names and directories under configured
  source paths remain mutable unless `do_not_mutate` excludes them. They
  validate the filters before the no-source short-circuit; full runs bypass
  this helper filtering. A changed-file run with no mutable source writes an
  empty results artefact and the `changed files contain no mutable source` note
  to the job summary. See the
  [mutmut workflow guide](mutation-mutmut-workflow.md) for the caller-facing
  configuration and behaviour.
- The mutmut workflow runs its outer command through
  `mutation_capture.py`, so failures during `uv` startup or the original-source
  baseline leave bounded stdout/stderr evidence even when mutmut never writes
  results or statistics. Each stream keeps its first 512 KiB; metadata records
  the exit status and truncation counts. Failure diagnostics upload separately
  from the optional result files, while a verification step makes missing or
  incomplete evidence an explicit failure. A hard job cancellation can still
  prevent verification and upload from running; no upload is guaranteed then.
- The mutmut runner builds an explicit child environment without inherited
  `INPUT_*` values only for `mutmut run`, because mutmut executes the caller's
  pytest baseline in-process. The parent environment remains unchanged for
  later result collection. It emits bounded outcome labels and the run's
  elapsed seconds without recording environment values or file paths.
  Changed-file runs validate `source_paths` before the no-mutable-source
  short-circuit, while a full run bypasses helper-side scope filtering. Its
  tests cover these environment, configuration-error and test-only-scope
  boundaries.
- Tool version pins default in the workflows because both report
  formats are unstable; a version bump must be paired with a parser check
  (`outcomes.json` fields for cargo-mutants; the `mutmut results --all true`
  line format for mutmut).
- `scoped_run_matrix(buckets)` receives the bucket mapping directly. The
  `DetectionConfig` type remains in use for the full-run and detection paths.
- The workflow checkout has a lifecycle, and both halves of it matter. Each
  job checks the workflow repository out into `workflow-src/` inside the
  caller's workspace, then relocates it to `$RUNNER_TEMP` before any mutation
  work begins, so a caller's tree-scanning tests — manifest sweeps, file
  inventories, lint-everything globs — never see foreign files in their
  baseline or mutant runs.

  Keep `Setup Rust` as a remote action reference pinned to a full SHA. GitHub
  materializes that action under its managed `_actions` directory, outside the
  caller's workspace, so its post hook survives relocation of `workflow-src`.
  No workflow step may reference an action through `./workflow-src/`; the
  `Setup Rust` step is guarded by `if: ${{ env.ACT != 'true' }}`, and the
  workflow-shape test enforces its full-SHA pin, guard, and no-local-action
  invariant. `Setup uv` must run before relocation because its cache-dependency
  glob hashes workflow scripts while they are still inside the workspace; Setup
  Rust has no such ordering requirement. The hosted smoke workflow
  `.github/workflows/test-mutation-cargo-post-hook.yml` runs Setup Rust, then
  relocates `workflow-src`, and reaches the real hosted job post phase.
- Unit tests fake the `cargo`/`uv` boundary with POSIX shell shims on
  `PATH`; those tests are skipped on Windows (the workflows only run on
  `ubuntu-latest`). Property-based tests in
  `workflow_scripts/tests/test_mutation_properties.py` cover the bucketing,
  translation, and parsing invariants. The Rustflags tests additionally retain
  native recording-child cases on Linux and Windows. Cheap properties in
  `test_mutation_cargo_rustflags_properties.py` sample Unicode scalar strings
  up to 256 characters, excluding CR, LF and NUL, and insert each forbidden
  character into generated prefixes and suffixes. They check literal command
  binding, encoded-key removal instructions, inherited values, input
  immutability, and rejection before tool lookup. They launch no subprocesses;
  actual child-environment removal remains covered by the finite integration
  cases. These bounds are sampled evidence, not a proof for arbitrary lengths.
- The act integration tests
  (`tests/workflows/test_mutation_workflows.py`) exercise the change-detection
  skip path end-to-end; the mutation-run path cannot be act-tested because stub
  binaries cannot be injected onto a `workflow_call` job's `PATH`.
  `test-mutation-cargo.yml` also declares `act-submodules-mode` and forwards it
  to the reusable workflow's `submodules` input. That case exercises only the
  workflow-call boundary: act bind-mounts the checkout, so it cannot clone a
  real submodule.
- Workflow-source resolution lives in the
  `.github/actions/resolve-workflow-source` composite action (see its README).
  Because that action performs the SHA resolution itself, the reusable
  workflows reference it by a hardcoded full-commit pin that must be bumped
  manually whenever the action changes — it is the one reference that cannot
  participate in the caller's version lockstep. Its act short-circuit and OIDC
  fail-fast branches are exercised by
  `tests/workflows/test_resolve_workflow_source.py`; the OIDC happy path is
  validated by every real run of the consuming workflows.

### `cargo-mutants` install contract

The `Install cargo-mutants` step in `mutation-cargo.yml` installs cargo-mutants
with `cargo binstall --no-confirm --locked`. `cargo binstall` falls back to a
source build when no prebuilt binary matches the runner, and it forwards
`--locked` to that fallback so the build resolves against cargo-mutants'
committed `Cargo.lock` instead of the newest permitted versions. Without
`--locked` the fallback can pull in a transitive crate whose MSRV exceeds the
pinned nightly toolchain (`cargo-platform 0.3.3` requiring rustc 1.91 broke a
scheduled run against `nightly-2025-06-26`), failing the install before any
mutant runs (issue #364).

Keep `--locked` on both binstall invocations — the version-pinned branch and
the unversioned (latest) branch — and keep the shape-test invariant
(`test_cargo_mutants_install_is_locked`) in sync. `cargo binstall` documents
`--locked` as passed through to every `cargo install` invocation it runs, which
is what makes the pinning effective on the source-build fallback.

## Mutation environment preflight

Both reusable workflows expose an opt-in `preflight` input. When it is enabled,
the lane runs `workflow_scripts/mutation_preflight.py` before any mutant is
enumerated and publishes one envelope naming every phase's verdict. The
declaration schema and caller-facing usage are documented in
[mutation-preflight.md](mutation-preflight.md); the decision to share one
contract rather than install it per repository is recorded in
[ADR 0011](adrs/adr-0011-shared-mutation-preflight.md).

The per-release copy-contract table in
`workflow_scripts/mutationpreflight/constants.py` gained a `3.8` entry that
keeps the `3.7` copy set, because only the stats hook moved in that release. A
preflight that assumed one release's set while another ran would certify the
wrong sandbox.

### Entry script and interpreter floor

`workflow_scripts/mutation_preflight.py` is the `uv run --script` entry point
both workflows invoke. It keeps the PEP 723 header the helper needs and
re-exports `app` and `main` from the `mutationpreflight` package beside it, so
both import roots work: `uv run --script` puts `workflow_scripts/` on the
import path and imports `mutationpreflight`, the test suite imports
`workflow_scripts.mutationpreflight`, and `console.py` chooses the reachable
`emit` once for either.

The helper is pinned to its interpreter floor `HELPER_PYTHON_FLOOR = "3.13"` in
`workflow_scripts/mutationpreflight/constants.py`. Its runtime is reported as
`helper_python` and judged independently of the project's interpreter; a
runtime below the floor is a finding.

### Phase modules

Each checking phase has one module, and `reporting.py` sequences them in the
order the declaration enables, alongside the manifest phase it owns. The
command line publishes each result, and `publication.py` shapes the report. The
package also holds the vocabulary and reading primitives the phases share.

| Module                    | Responsibility                                                                                                                                                                                                                                  |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `declaration.py`          | Selects exactly one declaration from the documents the adapter read, in `[tool.mutation-preflight]` or `.github/mutation-preflight.toml`, refusing both, unknown keys, and a requirement the lane cannot check.                                 |
| `interpreters.py`         | The interpreter phase: checks the helper floor and judges the project's range, reporting both runtimes separately.                                                                                                                              |
| `native.py`               | The locked native dependency's identity, declared revision and supported-python range, judged as a query, plus the lock comparison the checks must not move.                                                                                    |
| `probing.py`              | Runs the declared build/import probe, records its bounded evidence, and folds its verdict onto the judgement.                                                                                                                                   |
| `sandbox.py`              | Compares declared sandbox paths with the copy set of the selected mutmut release.                                                                                                                                                               |
| `commands.py`             | Checks that each required external command resolves and reports its declared version.                                                                                                                                                           |
| `checks.py`               | Runs each bounded declared check from its declared `cwd`, `env` and import root and returns its reviews; it writes no logs.                                                                                                                     |
| `check_boundary.py`       | Chooses the tree the checks run in, owns the sandbox lifecycle (the checkout on cargo, a fresh copy of the selected release's contract on mutmut) and writes each check's bounded logs.                                                         |
| `running.py`              | Runs one command with bounded output and wall clock and cleans up its process group; hosts `run_command`, the production runner.                                                                                                                |
| `resolution.py`           | Establishes that a declared command would run, without running it, on the `PATH` of the environment it will receive.                                                                                                                            |
| `diagnostics.py`          | Bounds a stream, reads the line a finding quotes, and matches a reported version as a token rather than a substring.                                                                                                                            |
| `reporting.py`            | Sequences the phases and gates them on the interpreter verdict, yielding each result as it finishes; publishing it is the command line's job.                                                                                                   |
| `publication.py`          | Renders the job summary, shapes the JSON report and its phase envelopes, and asks the evidence writer to publish them.                                                                                                                          |
| `models.py`               | The plain data the phases pass between themselves and the envelope; nothing here reads a file or runs a process.                                                                                                                                |
| `lockfile.py`             | Judges the records `uv.lock` holds, taking a revision from the field that records it rather than from a string in a URL.                                                                                                                        |
| `copy_set.py`             | Judges mutmut's per-release copy contract, including `source_paths` and `also_copy`.                                                                                                                                                            |
| `ports.py`                | The `Run` record and the narrow `Runner`, `CommandResolver`, `RequirementRule`, `DocumentReader`, `LockReader`, `ConfigurationReader`, `PathLocator`, `SandboxProvider` and `EvidenceWriter` protocols a phase reads the outside world through. |
| `documents.py`            | Reads the TOML documents a declaration may live in, keeping an absent optional document apart from a present one that cannot be read.                                                                                                           |
| `lock_records.py`         | Reads `uv.lock`'s package records, telling an unreadable lock apart from an absent one.                                                                                                                                                         |
| `mutmut_configuration.py` | Reads the mutmut configuration, including `setup.cfg`, and refuses a non-table `[tool.mutmut]` rather than falling back.                                                                                                                        |
| `checkout_paths.py`       | Locates a declared path, resolving its final link, and inspects whether a path is a directory.                                                                                                                                                  |
| `file_inspection.py`      | Inspects one path through `stat`/`lstat` and reads one file as TOML, so a refusal cannot read as absence.                                                                                                                                       |
| `repository.py`           | The composition point for the filesystem adapters: re-exports `DeclarationDocuments`, `LockRecords`, `MutmutConfiguration`, `CheckoutPaths`, `SandboxMaterializer`, `EvidenceFiles` and `load_shared_rule`.                                     |
| `schema.py`               | Validation primitives shared by the declaration and the mutmut table.                                                                                                                                                                           |
| `console.py`              | The single import seam that reaches `emit` from either import root.                                                                                                                                                                             |
| `cli.py`                  | The command line: `INPUT_*` options, lane and checkout refusal, assembly of `Run`, and the exit status.                                                                                                                                         |
| `__init__.py`             | Re-exports `app` and `main`.                                                                                                                                                                                                                    |

_Table 1: The `mutationpreflight` package's modules._

### Ports and adapters boundary

`ports.py` defines `Run`, the record a phase receives, as two named parts:
`Settings` (the checkout, both interpreters, the output directory, the selected
release, the ambient environment, the summary path, the ABI3 setting and the
shared rule with its problem) and `Ports` (`documents`, `lock`, `configuration`,
`paths`, `sandbox`, `evidence`, `resolver`, `runner`). Each port names one
capability, so a phase is handed only the ones it asks for. `Runner` returns
one command's bounded result or the reason it did not run; `CommandResolver`
returns the executable a command names, or why none resolves, without running
it; `RequirementRule` returns one finding per violation of a PEP 508 range; and
the read questions are split into `DocumentReader` (the declaration's
documents), `LockReader` (the lock's package records), `ConfigurationReader`
(the mutmut configuration) and `PathLocator` (where a declared path is), while
`SandboxProvider` covers the sandbox a check runs in and `EvidenceWriter` the
logs, summary and report. `run_command` in `running.py`, `resolve` in
`resolution.py`, and `DeclarationDocuments`, `LockRecords`,
`MutmutConfiguration`, `CheckoutPaths`, `SandboxMaterializer` and
`EvidenceFiles` in `repository.py` are the production adapters, wired into
`Run.ports` at the command line. `resolve(name, cwd, environment)` returns
`(resolved_name, explanation)`: a `None` name with an explanation means the
command does not resolve, and an empty explanation means it does.

No phase below the CLI reads `os.environ`, resolves a path, opens a document or
writes a report. `cli.py` is the edge where ambient state is read once: the
environment, `PYO3_USE_ABI3_FORWARD_COMPATIBILITY` and `GITHUB_STEP_SUMMARY`.
`run.ports.documents`, `run.ports.lock`, `run.ports.configuration`,
`run.ports.paths`, `run.ports.sandbox` and `run.ports.evidence` are the only
routes to the checkout, and `write_report` is the only publisher. A query phase
can therefore be shown to be a query: `test_mutation_preflight_boundaries.py`
gives it a runner that raises if any phase reaches for a command, a reader
stand-in that refuses every question without touching a path, and a signature
check that no query phase takes a `Run` or a `Runner` at all.

### Declaration contract

One declaration per repository, never both: `[tool.mutation-preflight]` in the
caller's `pyproject.toml`, or `.github/mutation-preflight.toml` for a
repository without one. Declaring in both is refused rather than ranked,
because which one binds the run would otherwise be a fact about the helper's
precedence rather than the repository's intent. Unknown keys are refused too,
so a typo cannot read as a requirement that is being checked when it is not.

- `sandbox_paths` is accepted only on the mutmut lane. Each path is relative
  to the checkout; an absolute path, a path containing `..`, a build output or
  cache entry, and a symlink resolving outside the checkout or into one of
  those directories are refused.
- A check's `cwd` follows the same containment rules and must resolve to a
  directory inside the sandbox.
- `timeout_seconds` defaults to 300 and is capped at
  `MAX_CHECK_TIMEOUT_SECONDS` (900), so a hung command cannot outlive the job.
- A repository that declares nothing is not a failure: the manifest and the
  declaration-backed phases report `skipped`, and the interpreter phase still
  runs.

### Helper and project runtimes

The helper's runtime and the project's runtime are different questions and are
reported separately:

- `helper_python` is the interpreter running the preflight, held to
  `HELPER_PYTHON_FLOOR`.
- `project_python` is the interpreter the caller selected, judged against the
  project's `requires-python` before any phase that would sync under it.
- `same_runtime` records whether the two are the same interpreter, rather
  than assuming it.

A rejected interpreter gates the phases that would act under it: a declared
native probe is not run, and the checks phase is skipped. The phases that only
inspect files still run, so `sandbox` and `commands` keep their findings;
`commands` still checks that a name resolves, but does not ask a pinned command
for its version. When `INPUT_PROJECT_PYTHON` is not supplied, the interpreter
phase reports `unknown` rather than failing.

### Reusing `requirement_violations`

The range judgement is not restated. `interpreters.py` imports the path, not
the function: `from .constants import HELPER_PYTHON_FLOOR, SHARED_RULE`. It
loads the module by that path and reads the rule with the exact line

```python
rule = getattr(module, "requirement_violations", None)
```

`SHARED_RULE` in `constants.py` resolves to
`packages/cv005-contracts/cv005_contracts/requires_python.py` under the
repository root. The module is loaded rather than imported as a package because
the caller's environment holds the caller's dependencies, not this
repository's. This is the rule closed in issue #565, so a bare `X.Y` is
accepted only when some patch release of that minor satisfies the range,
decided in one place rather than twice.

The load happens once at the command line. When it fails, `Run.rule` is `None`,
`Run.rule_problem` says why, and the range judgement reports `unknown` rather
than failing an interpreter the rule never read.

### Input wiring

| Lane   | Workflow input   | Environment variable   |
| ------ | ---------------- | ---------------------- |
| mutmut | `python-version` | `INPUT_PROJECT_PYTHON` |
| mutmut | `mutmut-version` | `INPUT_MUTMUT_VERSION` |
| cargo  | `project-python` | `INPUT_PROJECT_PYTHON` |

_Table 2: Workflow inputs that reach the preflight's environment._

Each lane also sets a literal `INPUT_LANE` (`mutmut` or `cargo`) and an
`INPUT_OUTPUT_DIR`: `mutation-preflight-diagnostics` on the mutmut lane, and
`${runner.temp}/mutation-preflight-diagnostics` on the cargo lane. The cargo
directory sits outside the checkout because cargo-mutants copies the whole
working tree and would otherwise mutate the diagnostics as source. Neither
workflow sets `INPUT_HELPER_PYTHON` or `INPUT_REPOSITORY`; the helper defaults
them to its own running version and `.`.

The output directory holds `mutation-preflight.json` and, per check,
`checks/<index>-<sanitized-name>.stdout.log` and `.stderr.log`. The mutmut lane
uploads `mutation-preflight-diagnostics-mutmut` from
`mutation-preflight-diagnostics/`, and the cargo lane uploads
`mutation-preflight-diagnostics-<slug>-<shard>` from its temporary directory.
Both upload under `always()` when `preflight` is enabled — the mutmut lane also
requires change detection to have found changes — because a failed preflight is
exactly the case whose diagnostics need publishing. Both use
`if-no-files-found: error`.

### Test modules

- `test_mutation_preflight.py` — the end-to-end phases and the sandbox: one
  case per failure issue #591 recorded, paired with the repository passing once
  the requirement is declared or satisfied.
- `test_mutation_preflight_checks.py` — declared checks, their logs, and the
  sandbox copies a check runs against.
- `test_mutation_preflight_commands.py` — declared commands and the probe that
  selects the project interpreter.
- `test_mutation_preflight_output.py` — bounded capture and version-token
  matching for what a command printed.
- `test_mutation_preflight_native.py` — the declared native package, its lock
  entry, revision and supported range.
- `test_mutation_preflight_native_probes.py` — when a native probe runs, and
  what a failing one reports.
- `test_mutation_preflight_report.py` — the phase envelope, the JSON report
  and the step summary.
- `test_mutation_preflight_boundaries.py` — query phases that write nothing
  and run nothing, sandbox materialization, process-group cleanup, and usage
  errors.
- `test_mutation_preflight_properties.py` — Hypothesis properties for the
  pure rules: bounded capture, the version matcher, and the sandbox path rules.
- `test_mutation_preflight_docs.py` — loads the fenced examples in
  [mutation-preflight.md](mutation-preflight.md) and holds them to the helper's
  own parser and options.

Shared helpers live in `mutation_preflight_support.py`: a checkout builder and
the `Outcome` record a test asserts on. The `run_preflight` fixture in
`workflow_scripts/tests/conftest.py` runs the command line in-process through
its `INPUT_*` contract and returns the exit status, the phase envelopes keyed
by name, the verdict, and everything printed.

### ABI escape hatch

`PYO3_USE_ABI3_FORWARD_COMPATIBILITY` is read once at the command line and
carried in `Run.abi3`, defaulting to `"unset"`. The native phase records it as
`abi3_forward_compatibility` in its evidence. It is recorded for diagnosis and
never treated as proof that an interpreter is supported: the escape hatch skips
a version check rather than passing one, so support that cannot be established
stays `unknown`.

## The `cv005-contracts` library

`packages/cv005-contracts` holds the CV-005 CodeScene coverage and `codescene`
environment contracts that consumer repositories once copied by hand. It is
installed from a full shared-actions commit and run as `cv005-contracts check`;
the package README is its users' guide. This section records what a maintainer
of this repository needs.

- **Lane.** `.github/workflows/test-cv005-contracts.yml` runs the package's
  `make check-fmt lint typecheck test mutation-ledger` on Python 3.12 to 3.14,
  only for a change to the package or the workflow. The seven self-test lanes
  for actions the library cannot affect skip library-only changes with
  `paths-ignore`; `tests/workflows/test_cv005_contracts_lane.py` pins that set
  exactly and refuses the ignore on any required workflow, the main-branch
  publisher and the Dependabot automerge caller.
- **Mutation ledger.** `tests/mutations.toml` names, for each clause, one exact
  substitution and the test that must fail once it is applied. The harness runs
  only the named test, in parallel, each mutation in its own copy of the
  package, and refuses an anchor that no longer occurs exactly once. A clause
  is proved in both directions: a fixture that fails without it, and a narrow
  case that passes when it is over-broadened.
- **Artefact paths.** `report_paths.could_hold_the_report(entry, report)`
  judges one line of a lane's `upload-artifact` `path` by what it could select,
  so `publish-artefact: 'false'` cannot be defeated by an upload of `.`, a
  parent directory, a glob or an unresolved expression. Its order is fixed: a
  negation clears; the report's name refuses; any `${{` is judged before an
  absolute prefix (`/tmp/${{ x }}` can climb out); an absolute or `~` path
  clears only under `/tmp/` with no `..`; brace alternatives are each judged as
  whole entries; `..` refuses; a glob is tried against the report and each
  directory above it; a plain path refuses when it is the workspace or a prefix
  of the report. A class the reader cannot compile (`[z-a]`) refuses. The
  module has no glob dependency: `_glob_regex` translates `*`, `**`, `?` and
  classes, keeping `-` a range operator. Two helpers are public for reuse.
  `report_paths.entries_of(path)` takes the step's `path` value (any type, or
  None) and returns its stripped, non-blank lines, with no lines for None.
  `expressions.yielded_operands(expression)` takes a whole `${{ }}` expression
  and returns the last `&&` operand of each top-level `||` alternative, the
  only values it can produce, and raises `ConditionError` on unbalanced quotes
  or parentheses. `tests/test_report_paths.py` holds a breaching and a narrow
  case per reading and four bounded exhaustive properties with built oracles:
  prefix against sibling, a starred component, scratch traversal and expression
  results. The origin was chutoro's pre-adoption `report_paths.py`.
- **Upload scope.**
  `hardening.lane_hardening_violations(closure, declared, repository)` takes
  the repository (default empty) so a step naming this repository's own action
  at an `@ref` is refused rather than read as a remote action; relative `./`
  local actions are followed whatever it holds. `_report_holders` files each
  place that shares a workspace with a lane's report: the lane job's steps
  under its workflow, each local action that job reaches by `called_actions`
  (followed through other actions in the closure) under the action's path, and
  later `self-hosted` jobs reached by `needs` under their workflow, with the
  local actions those jobs run too; a place reached by several lane jobs holds
  all their reports, and places are keyed by workflow and job identifier so the
  order is stable. Only those steps are judged by
  `report_paths.could_hold_the_report`. The scope exists because the rule once
  judged every `upload-artifact` in the closure, which refused benchmark,
  release and sccache-statistics uploads on other runners (chutoro, cuprum,
  mriya, rstest-bdd); `tests/real_workflows` holds trimmed copies of those
  workflows and `tests/test_lane_upload_scope.py` the refusals that must stand.
  Hosted runners start clean, so a later hosted job is not read; a
  `self-hosted` one is, because GitHub gives no clean-instance promise there.
  `runner.temp` sits outside the workspace, so `${{ runner.temp }}/` plus
  literal text with no climb clears. `_job_guarded` lets a lane job exclude
  other named events when its step carries the pull-request guard.
- **Parity exclusion.** The parity rule leaves out environment keys that pin or
  place a tool (`*_VERSION`, `*_REV`, `*_SHA256*`, uv directories, Cargo
  retries) on the ground that `generate-coverage` never reads them.
  `tests/workflows/test_cv005_parity_exclusions.py` reads the action's
  `action.yml` and scripts and fails if it reads any such key, so an edit to
  the action starts it. The fix it asks for is to list the key in
  `parity.ACTION_READ_KEYS`, which makes it compared.
- **`requires-python`.** `requires_python.py` reads `project.requires-python`
  from the repository's `pyproject.toml` when there is one and holds the
  configured `interpreter` inside it, using `packaging`'s specifier evaluation;
  `packaging` is therefore a runtime dependency of the library. A bare `X.Y` is
  decided from the patches next to each bound the specifier names in that
  minor, since membership can only change at a bound, and
  `tests/test_requires_python_properties.py` checks that choice against a
  direct walk over generated intervals and exclusions.
- **Declared shapes.** A repository declares an `[[exception]]` (one waived
  clause, with its ruling, reason and optionally the command that replaces the
  action) or a `[[pairing]]` (a lane leg mapped to the publisher leg it
  ratchets against, with the matrix cell, the declared differences and the
  selecting conditions) in `.github/cv005.toml`. Neither passes silently:
  waived findings print on every run, and a stale or ungrounded declaration is
  itself a finding.

## Running the Test Suite

```bash
make test          # docstring examples, then the full suite
make doctest       # docstring examples alone
make check-fmt     # Ruff formatting check
make typecheck     # Ty, resolving imports through .venv
make lint          # Ruff lint + action-validator + markdownlint
```

### Hypothesis deadlines

A Hypothesis property that writes files or starts a process sets
`deadline=None`. Its duration measures the host's load rather than the code, so
Hypothesis's default 200 ms deadline turns contention into a `FlakyFailure`
that names the wrong cause. A larger deadline only moves the load at which the
property fails, so the deadline is removed, not raised. The
`stage-release-artefacts` properties share one settings object in their
`conftest.py` for this reason (#487), and a test asserts that it carries no
deadline.

## `generate-coverage` no-tests tolerance

nextest has exited 4 (`NO_TESTS_RUN`) on an empty test selection since 0.9.85,
and `use-cargo-nextest` has defaulted to true since nextest was adopted (#231),
so a workspace with no tests fails the coverage step. The `allow-no-tests`
input (default `false`) is the opt-out. The path is:

- `action.yml` declares the input and forwards it to the Rust step as
  `INPUT_ALLOW_NO_TESTS`.
- `run_rust.py` resolves it in `_resolve_features` into
  `FeatureSelection.allow_no_tests`, and `main` also accepts an
  `--allow-no-tests` option.
- `get_cargo_coverage_cmd` renders `--no-tests=pass` after `--workspace` only
  when `use_nextest` and `allow_no_tests` are both true, because the flag is a
  nextest option. The cucumber.rs run builds its command through the same
  function and receives the same setting.

It is explicit, not the default, because a silent pass would hide a test filter
that selects nothing by accident; the design note in
[generate-coverage-design.md](generate-coverage-design.md) records that
decision. The tests are `test_generate_coverage_allow_no_tests.py` (manifest,
rendered command and the in-process path) and
`test_generate_coverage_allow_no_tests_subprocess.py` (the child process, with
cargo stubbed, for both the primary and the cucumber command).

## Docstring examples are executed

Every `>>>` in this repository is collected, and every collected example is run
unless it carries `# doctest: +SKIP`, so a wrong one stops the gate. A skipped
example is collected and deliberately not executed; there is one, and the
reason is below.

Before this, nothing collected them. `pytest.ini` names its testpaths
explicitly and the `test` target passed no doctest flag, so 63 example lines
across nine files were inert. Nine had never been true: two referenced names
the example never imported, two depended on a `Cargo.toml` beside the working
directory, and one carried a continuation marker left inside its expected
output by a formatter that reflowed a docstring nobody was checking.

### What runs, and why it is a list

`make doctest` runs `pytest --doctest-modules` over `DOCTEST_PATHS` in the
Makefile. `make test` depends on it, so the examples run first locally and a
broken one stops the gate before the suite.

`ci.yml` runs the target as its own step as well, and that is not redundant. No
job here runs `make test`: the macOS and Windows legs run `uv run pytest`, and
the Linux suite runs under the coverage action, which builds its own `pytest`
invocation. Depending on `test` alone left a wrong example passing every job on
a pull request while failing on a developer's machine, which is the wrong way
round. The contract asserts that step by the command it runs, never by its name.

The variable names modules rather than the whole tree, which looks like the
beginning of a maintenance problem and is a deliberate trade. Running
`--doctest-modules` across the repository fails at import in twenty-one places,
because many action scripts are importable only with the `sys.path` their own
action sets up. Collecting them all is not available.

A list is itself a trap, and this repository has already been caught by it once:
`pytest.ini` used to name workflow contract modules one at a time, and six
modules that were never listed ran nowhere and passed by never running. So the
list does not stand alone.

### The rule that keeps the list honest

`tests/workflows/test_doctest_coverage.py` finds every tracked Python file
carrying a `>>>` and fails, naming the file, when the `doctest` target would
not collect it. It also asserts that the list is non-empty, that every path in
it exists, and that a directory covers what is beneath it rather than what
merely shares a prefix, so `pkg` does not read as covering `pkgx`.

Naming a file proves the file holds a prompt. It does not prove pytest will run
it, so the rule counts both the prompts in a file and those inside a docstring
`doctest.DocTestFinder` walks, and fails when the two differ. An example in an
attribute docstring, the string literal after an assignment, is rendered by
Sphinx, never bound by Python and never reached by the finder.
`test_support/ansi.py` carried two of those, and the path rule alone called
that file covered while both examples were inert.

Tracked, via `git ls-files`, rather than a walk of the working tree. That
distinction is load-bearing and was learned the hard way: the coverage action
builds a throwaway environment at `.venv-coverage` in the working directory,
and a walk behind a deny-list naming `.venv` did not exclude it, so the rule
failed in CI on a third-party docstring. No deny-list of directory names stays
complete. What git tracks is exactly this repository's own source.

Adding a module with examples therefore needs one line in `DOCTEST_PATHS`, and
forgetting it fails a test that says which file and which variable, rather than
passing quietly.

Two more modules hold the rule itself to account.
`tests/workflows/test_doctest_target.py` runs `make -f Makefile doctest` in a
temporary workspace with the `uv` boundary stubbed, so it asserts the recipe
passes `--doctest-modules` and every `DOCTEST_PATHS` word to pytest, and that a
wrong example in that workspace exits non-zero.
`tests/workflows/test_doctest_reachability_property.py` generates modules with
nested scopes, redefined names and constant or undecidable conditions, and
checks the reachability model against `doctest.DocTestFinder` as the oracle.

### Writing an example that can run

Three habits account for every failure found here.

- **Import what the example uses.** A docstring is not inside its
  module's namespace for the reader following it, so `Path` needs its import
  shown.
- **Build what the example reads, and take it away again.** A function
  that reads a manifest needs one on disk; assuming a file in the working
  directory is neither honest nor checkable. Use
  `tempfile.TemporaryDirectory()`, bound to a name, and call `cleanup()` on it
  as the example's last line. `tempfile.mkdtemp()` leaves removal to the caller
  and nothing here is the caller, so every run of the gate would leave a
  directory behind. Prefer the explicit `cleanup()` to a `with` block, because
  a narrative spanning several prompt blocks with prose between them cannot sit
  inside one block. Where two scenarios share a docstring and their paths allow
  it, give the second a subdirectory of the first rather than a second
  temporary root.
- **Make host-dependent output elided, not asserted.** `run_cmd` echoes
  the absolute path it resolved on `PATH`, which differs between a laptop and a
  runner, so those examples use `# doctest: +ELLIPSIS`.

A docstring whose examples use `\n` must be a raw string. Otherwise Python
turns the escape into a real newline when it parses the module, and doctest
then reads the rest of the example as prose.

`# doctest: +SKIP` is available and is not a way out of a wrong example. It is
for an example that would do something a gate must not, and the reason belongs
in the prose beside it. There is one here: the `run_fg` example in `cmd_utils`,
which would run the whole test suite.

## `install-nixie` Action Maintenance

The composite action boundary is `.github/actions/install-nixie/action.yml`. It
requires `uv` and Cargo on `PATH`. It first probes `cargo binstall -V` and
conditionally bootstraps cargo-binstall 1.24.0 through the shared
`.github/scripts/install_binstall.sh`, the one installer that `setup-rust`,
`install-binstall`, `install-nixie` and `install-mdtablefix` all run. Its
`unzip` fallback for Windows is described under
[The `unzip` fallback](#the-unzip-fallback). The later CLI installation step
checks for `uv` and Cargo, and fails before installing Merman or Nixie if
either is absent. The action exposes three pins: `nixie-version` defaults to
`1.1.0`, `merman-version` defaults to `0.8.0`, and `python-version` defaults to
`3.14`. Keep those public inputs and their defaults synchronized with the
action README and users' guide.

Linux Merman releases link against the runner's glibc: 0.8.0 and 0.12.2 need
2.38 (Ubuntu 24.04), and 0.7.0, 0.10.0 and 0.11.0 need 2.35 (Ubuntu 22.04). The
action does not gate on glibc; on a failed version probe it reports the
runner's glibc, with advice only below 2.38.

Merman is installed through `cargo-binstall`, with the strategy that compiles
from source disabled. The action accepts any numeric `major.minor.patch`
`merman-version`, maps `Linux/X64`, `Linux/ARM64`, `macOS/X64`, `macOS/ARM64`,
and `Windows/X64` to the matching target triple, and passes an exact `=`
version requirement. A version with no compatible prebuilt release fails closed
rather than compiling; do not add a source-build or `cargo install` fallback.
The action stores Merman at
`${XDG_CACHE_HOME:-${HOME}/.cache}/merman/<version>/bin` (`.exe` on Windows)
and reuses an entry only when it runs and reports the exact requested version;
a mismatched or unusable entry is removed and reconciled through
`cargo-binstall`. Callers that persist the action's cache must include
`${XDG_CACHE_HOME:-${HOME}/.cache}/merman`.

The release lookup is authenticated with the job token, which the step maps
under `MERMAN_GITHUB_TOKEN` rather than `GITHUB_TOKEN`. The fragment captures
it, clears it and any inherited `GITHUB_TOKEN` or `GH_TOKEN`, and re-supplies
it with an assignment prefix on the single `cargo binstall` command. That split
is deliberate: the cache probe runs an unsigned downloaded executable, and no
other child may inherit a credential. Keep the token out of the rest of the
step environment, and keep a job with no token on the unauthenticated path
rather than passing an empty string. Adding a runner pair requires focused
tests and synchronized user-facing documentation; fail closed for a target that
has no prebuilt release.

Trust in Merman comes from crates.io package metadata and checksums and from
the binary sources `cargo-binstall` selects. Signatures are checked when the
release supplies them, and unsigned binaries are accepted. The action's own
verification is that the installed command runs and reports the requested
version; the action does not embed release-specific SHA-256 digests. That is a
deliberate change of trust model, not an omission, and user-facing
documentation must not describe the action as checksum-verifying its download.
ADR 0010 records the decision and its verification limits.

Nixie reconciles its exact package version with ordinary `uv tool install`.
After obtaining the `uv tool dir --bin` directory, the action checks for the
`nixie` executable shim and repeats the installation with `--force` only when
that shim is absent. Do not add a `nixie --version` probe. Both Merman and
Nixie executable checks must succeed before their directories are written to
`GITHUB_PATH`. On Windows, convert the native `uv` directory to a Git Bash path
for executable checks, while retaining the native directory for `GITHUB_PATH`.

`.github/actions/install-nixie/tests/test_action.py` is the behavioural test
boundary. Changes must retain coverage for a warm Merman cache, a cold
`cargo-binstall` install on every supported target, a wrong-version or unusable
cache entry being reinstalled, malformed and unsupported-version failures, an
install that exits zero without leaving a usable executable, normal and forced
Nixie reconciliation, Nixie installer failure, the missing-prerequisite
boundary, the token reaching only `cargo binstall`, and the no-PATH-export
failure boundary.

`.github/workflows/test-install-nixie.yml` is the runner-backed boundary. It
runs the action on `ubuntu-24.04-arm`, `ubuntu-24.04` and `macos-15`, reads the
default `merman-version` from `action.yml`, asserts that `merman-cli --version`
reports it and that `nixie` runs, then installs again and asserts that the
cached `merman-cli` file was not replaced. A separate `ubuntu-22.04` job
asserts that the default install fails, that the runner's glibc is below the
2.38 floor the diagnostic cites, and that the cached binary cannot start. The
lane runs only when the action, the two scripts it calls or the workflow
change, and it is not a required check.

## `install-yaml-lint` Action Maintenance

The composite action boundary is
`.github/actions/install-yaml-lint/action.yml`. It has one step and no inputs:
the three tool versions and the per-platform SHA-256 digests live as literals
at the top of the script. To bump a tool, download every archive for the four
supported platforms, compute each digest from the download (actionlint's
published checksums file is a cross-check, not the source), and change the
version, digests, action README, changelog, the users' guide and the tests
together. yamllint is installed with an exact `==` pin and without
`UV_CACHE_DIR` or `UV_TOOL_DIR`, so the Concordat uv rules have nothing to flag.

`.github/actions/install-yaml-lint/tests/test_install_yaml_lint.py` is the
behavioural test boundary. It runs the script against stubbed `uv` and `curl`,
substituting the fixture archives' digests for the pinned ones, and must keep
covering the cold install, the warm cache, a digest mismatch, an unsupported
platform and a missing `uv`.

## `df12-skylos` and `df12-duplication` action maintenance

Both manifests carry the package commit as the literal `DF12_SPEC` step
environment value, a literal so that Concordat's UV-006 can read the exact pin;
a test asserts the two agree. To move the estate, change both literals, the two
READMEs and the users' guide together, after the package release is the commit
you name. The nose digests live in
`df12_python_lints/duplication/releases.json` in the package, never here. The
scripts run against a stubbed `uv` in
`.github/actions/tests/test_df12_lint_actions.py`; the real package and
detector run in `.github/workflows/test-df12-lint-actions.yml` over the trees
under `.github/df12-fixtures`. The commands' own behaviour is tested in
df12-python-lints, not here.

## `install-mdtablefix` action contract

The composite action boundary is
`.github/actions/install-mdtablefix/action.yml`. It declares eight steps whose
order is itself part of the contract: validate the inputs, reject an
unsupported platform, probe the cache and `cargo-binstall`, install
`cargo-binstall` when the probe asked for it, report a failure of that
installer, run the hardened `cargo binstall`, verify the executable against the
SHA-256 the release publishes, and verify the installed version. The checksum
step precedes the version check so that an executable which fails verification
is removed before it is ever run.

The `version` input is optional and defaults to 0.6.1, the release the estate
pins; it accepts any explicit version from 0.5.1, the floor below which the
platform list and `binstall` metadata differ. A test omits it and asserts the
run installs and verifies 0.6.1, so the default is checked as behaviour and not
only as metadata.

The optional `sha256` input must be empty or 64 hexadecimal digits; anything
else is refused with `install-mdtablefix.result=invalid-input` before any step
runs. When it is set it takes precedence over the release's published digest:
the checksum step downloads nothing and reports
`install-mdtablefix.checksum=pinned`, and the probe hashes a cached executable
before running it, treating one that does not match as no cache. Without it the
step fetches the platform's `.sha256` once over HTTPS and reports
`install-mdtablefix.checksum=published`. Every failure path (a mismatch, a
failed or malformed download, a hashing error) goes through `step_error`, which
records `checksum-failed` and removes the executable.

The platform gate precedes the cache probe deliberately. A cached executable
must not be able to report success on a runner for which no prebuilt release
exists, which is the failure `install-whitaker` had to be corrected for.

`cargo-binstall` is probed by running `cargo binstall -V`. A bare `command -v`
reports a Cargo subcommand shim that cannot run as present, which is the defect
recorded in issue #420. A composite action cannot make a `uses:` step
conditional on a shell result directly, so the probe writes an
`install-binstall` step output and the install step carries an `if:` over it.
The install step runs the shared `.github/scripts/install_binstall.sh`, which
pins cargo-binstall v1.24.0 and the installer's SHA-256; the `binstall-version`
input is validated but ignored. The script's `unzip` fallback for Windows is
described under [The `unzip` fallback](#the-unzip-fallback).

That installer step is the only one whose failure the action cannot annotate
from inside, so a step guarded by `failure()` and the probe's
`install-binstall` output follows it and reports
`install-mdtablefix.result=binstall-unavailable`. The guard is narrow because
the probe publishes that output only when it succeeded, so the upstream step is
the only thing that can have failed between the two.

The install passes `--disable-strategies compile`, so a missing prebuilt asset
fails closed rather than compiling in CI, and
`--bin-dir '{ bin }{ binary-ext }'`, which overrides `mdtablefix` 0.5.0's
`bin-dir = "."` metadata. cargo-binstall 1.22 rejects that metadata with
"bin-dir configuration provided generates empty source path" and, with
compilation disabled, the install fails outright (leynos/mdtablefix#458).
Remove the override and its tests once a pinned release carries fixed metadata.

The action caches nothing. The caller owns `bin-dir` and its key, so tool
caches keep one owner each. Widening the supported platform list requires a
published prebuilt asset, an updated platform gate, updated tests, an updated
runner-backed workflow, and synchronized user-facing documentation; fail closed
until all five exist.

### Test boundary

`.github/actions/install-mdtablefix/tests/` holds four modules. The manifest
tests read `action.yml` only and pin the step order, the input table, the
upstream SHA, and the hardening flags. The input tests run the real validation
fragment. The install tests drive every fragment in manifest order against a
stubbed `cargo`, covering the cached, binstall-present, binstall-installed,
version-mismatch, install-failed, binstall-unavailable, and no-prebuilt
outcomes, and what the action reads from an executable it did not write: a
report spanning several lines, an overlong one, and a `cargo binstall` that
exits zero having installed nothing. The property tests generate inputs and
check the validator against its documented grammar.

The stub refuses to install unless it receives the `--bin-dir` override, so
dropping that override fails the suite rather than passing silently and failing
on a runner. A Bash 3.2 guard rejects `${var,,}`, `mapfile`, `readarray`, and
associative arrays in any fragment, because macOS runners ship Bash 3.2.

The action reports each failure by checking an exit status rather than from an
`ERR` trap, which is what `install-whitaker` uses. Both work on a runner. A
checked status is additionally invariant to how the fragment is invoked, which
is worth having but is not a reason to change `install-whitaker`.

The property tests state the grammar from the documentation rather than from
the fragment, so a fragment that drifts from what is documented fails them.
They generate version strings and `bin-dir` values, assert the fragment admits
exactly what the documentation admits, and assert no rejection is silent.
Absolute candidates are rooted inside the test's own sandbox: the property is
about the grammar, not about whether the host permits a directory at the
filesystem root. That distinction is what first surfaced a `mkdir` failure
leaving no annotation behind.

`.github/workflows/test-install-mdtablefix.yml` is the runner-backed boundary.
Its `ubuntu-latest` job installs the pinned version, asserts what the
executable reports, then puts a failing `cargo` stub on `PATH` and invokes the
action again: a second run that reaches `cargo-binstall` fails the job, so the
cached outcome is proved rather than read out of a log. Its `macos-15` job
asserts the fail-closed contract and that no executable was left behind.

### Composite fragment harness

`composite_fragments.py` at the repository root runs a composite action's Bash
fragments outside GitHub Actions. It resolves the expressions the composite
manifests use, evaluates each step's `if:`, and threads `$GITHUB_OUTPUT`
between steps, so a test exercises the real step boundaries.

The condition grammar covers `&&`, `||`, `!`, parentheses, `==`, `!=` and the
status functions `success()`, `failure()`, `always()` and `cancelled()`. A
condition without a status function carries an implicit `success()`, as on a
runner. An unsupported token, function or expression raises `AssertionError`
with `unsupported step condition` rather than silently skipping the step. The
condition-grammar tests live in
`.github/actions/tests/test_composite_fragments.py`.

`install-whitaker` uses this module too. It carried a private copy until it was
folded in by issue 449; that copy invoked fragments with `bash -c`, and so
lacked the guarantee below.

A step crosses that boundary as a `CompositeStep`, a `TypedDict` naming the
keys a manifest may declare. A manifest is untyped YAML, so each action's test
helper casts to it once where it parses, and every reader downstream has a
contract instead of a mapping of unknowns.

The harness has its own tests in
`.github/actions/tests/test_composite_fragments.py`, because a defect there
makes every suite built on it report an outcome no runner would produce. They
cover reading `$GITHUB_OUTPUT` back, including a single-line value that contains
`<<` and must not be read as a heredoc opener, the expression subset, the
implicit `success()` an `if:` without a status function carries, which exit
code a run is judged by, and how a fragment is invoked.

That last one is not a formality. A runner writes a composite `run:` fragment
to a file and executes that file. The harness originally passed the same text to
`bash -c`, and the two are not equivalent: Bash 3.2, which macOS runners ship,
replaces itself with the last command of a `bash -c` string when that command
is external, discarding any `ERR` trap along with the shell. Bash 5 suppresses
that optimization when a trap is set. So a fragment that reported its failure
from a trap passed on Linux and, on macOS, failed with no annotation and no
metric, and the harness was the only thing that differed. Measured on
`macos-15` across six cases: every combination fires except `bash -c` with an
external last command on Bash 3.2. Two tests hold the line, one asserting a
fragment's `$0` names a file and one asserting a fragment's `ERR` trap fires
when its last command fails.

## `rust-build-release` Action Architecture

### Man-Page Path Strategy

The `rust-build-release` composite action stages compiled Rust man pages for
release packaging. Man pages are expected at a deterministic location:

```text
target/generated-man/<TARGET>/<PROFILE>/<bin>.1
```

This path is written by the consuming project's `build.rs` script. The build
script derives `target/` from `CARGO_TARGET_DIR` when that variable is set (as
it is when `cross` mounts the workspace inside a Docker container), and
otherwise walks five ancestor levels of Cargo's hash-dependent `OUT_DIR`.

If the stable path is absent the staging step falls back to scanning
`target/<triple>/release/build/*/out/` - the legacy Cargo build-output location

- and emits a `::warning::` annotation. Zero or multiple matches in the legacy
location are fatal errors.

When `skip-man-page-discovery` is set to `'true'`, the staging step bypasses
all man-page discovery and installation; no `man-path` output is written to
`GITHUB_OUTPUT`. When it is `'false'` (the default), the existing stable-path
and legacy fallback behaviour applies. Callers that generate man pages in a
post-`cross build` step, for example via `cargo-orthohelp`, must set this input
to `'true'` and handle staging themselves.

### Fingerprint Invalidation

`build.rs` emits `cargo:rerun-if-env-changed=CARGO_TARGET_DIR` so that a change
in the Docker bind-mount target directory (e.g. between cached and uncached CI
runs) forces the build script to rerun and regenerate the man page at the
correct stable path.

### Build Observability

`build.rs` emits a `cargo:warning=writing man page to ...` diagnostic so that
the chosen stable path is visible in the `cargo build` log. The staging step
emits
`::warning::stable man-page path ... was absent; using legacy fallback ...`
when the fallback activates.

### Testing

Shell-script behaviour of the staging step is exercised by
`.github/actions/rust-build-release/tests/test_stage_script_behaviour.py`,
which extracts the `stage-artefacts` run block from `action.yml`, parametrizes
it, and runs it under bash. Five scenarios are covered: stable path present,
legacy fallback, missing man page (error), multiple legacy matches (error), and
skip mode (no man-page staging, binary only). Tests are automatically skipped
on Windows.

### Cargo target ownership in integration fixtures

The `linux-packages` and `rust-build-release` suites both read
`CARGO_TARGET_DIR` once in `packaging_project_paths` and pass that explicit
value to `clone_packaging_project(clone_root, project, *, inherited_target)`.
Callers must supply `inherited_target`, using `None` when the process has no
override. The fixtures allocate a unique `packaging-source-*` directory under
`target/pytest-integration/<worker>/` and yield a cloned project. The fixture
keeps that source tree alive until its build and package children finish; only
the allocated directory is cleaned, while inherited targets outside it are
borrowed.

`clone_packaging_project` copies sources, validates the selected root, and
freezes it on the cloned project. It preserves any copied output directories.
`packaging_project_scope` then explicitly calls `_remove_cloned_outputs` to
remove stale clone-local `target` and `dist` before yielding the project.
Resolve `CARGO_TARGET_DIR` from the Cargo project's working directory. For
example, if the cloned project is
`target/pytest-integration/main/packaging-source-a1b2/rust-toy-app`, an
inherited value of `../cargo-target` yields the lexical path
`target/pytest-integration/main/packaging-source-a1b2/rust-toy-app/../cargo-target`,
equivalent to
`target/pytest-integration/main/packaging-source-a1b2/cargo-target`. The pure
resolver retains this lexical form and does not access the filesystem or
process environment. A separate validator resolves paths to reject targets under
`/tmp`, including symlinks into `/tmp`; drive-relative Windows paths such as
`D:build` are rejected before resolution. A missing override selects the fresh
project's `target` directory. The packaging fixture freezes the path as
`PackagingProject.target_root` and uses it for the build child's
`CARGO_TARGET_DIR`, man-page lookup, package `INPUT_BINARY_DIR`, and executable
lookup for permission setup.

`build_release_artefacts(project, target, *, environment, config=...)` requires
the caller to pass a captured environment mapping explicitly. The composition
root merges Plumbum and process values, then the helper copies those values for
the toolchain and build commands. The build child receives the frozen target
and the explicit Podman engine override. The mapping and parent process
environment remain unchanged. `package_project` requires a project whose target
root was frozen by clone setup and routes `INPUT_BINARY_DIR` through that root.

The packaging fixture captures Plumbum's child environment and the process
environment before the build. Process values override Plumbum values. The
explicit mapping is copied for both toolchain installation and compilation,
then the build command receives its frozen target root and Podman selection. The
`build_release_artefacts` call does not read or modify the process environment.

The `setup-rust` rustc-wrapper fixture uses a fresh `wrapper-source-*` tree
under the same per-worker parent. Its resolver likewise validates explicit
inputs without allocation or environment reads. The build scope borrows an
inherited target without registering it for cleanup; when no target is
inherited, it creates and owns a unique fallback. A relative target inside the
fresh source scope is removed with that source tree, while a relative target
that escapes the scope and an inherited shared target remain untouched. Build
children receive a copied environment with the selected target, leaving the
parent environment intact. Preserve the inherited outer `RUSTC_WRAPPER`,
`RUSTDOC`, and shared Cargo cache; use the workspace-wrapper spy to observe
compiler calls while delegating any inherited workspace wrapper. Shell-only
checks run the repository's wrapper-export fragment and inspect its workflow
outputs. Fixture forwarding checks qualify the observer harness; the separate
Cargo probes retain the inherited admission wrappers.

#### Shared packaging test support

The repository-level `test_support/` package holds reusable fixture contracts
for the action test suites. It receives paths, captured environments and
command callbacks from each suite. The action-local `_packaging_utils` facade
retains its command-provider seams and exposes the shared records and helpers.
These APIs support tests and do not form part of the actions' runtime inputs.

See the [packaging modules](repository-layout.md#packaging-test-support) for
the module ownership map. A source project has no `target_root` until a clone
freezes one. Use
`packaging_project_scope(project, owned_parent, *, inherited_target)` for a
fixture that needs allocation and cleanup around its build/package children.
The allocation parent must resolve outside both `/tmp` and the source project,
including symlinks. A relative sibling such as `../build-scopes` is valid. Use
`clone_packaging_project(clone_root, project, *, inherited_target)` when the
caller already owns a source directory and manages its entire lifetime. Both
routes validate the target and propagate filesystem errors. Invalid target
selection or allocation raises `ValueError`. A `BuildArtefacts.man_page` path
remains usable only while its target output survives, so retaining the record
does not extend an owned scope's lifetime.

Use the existing target helper names for private path calculation and
validation. `build_release_artefacts` intentionally chooses the shared helper's
default rustup lock at this fixture composition boundary. The helper derives
its identity lazily from the inherited temporary directory and user ID, so
workers within an invocation share it. Invocations with different temporary
directories have different default identities. Direct users of the helper can
supply `lock_path` when they need an explicit shared identity. The platform
fallback remains the same.

On platforms with `fcntl`, the rust-build-release smoke modules import the
shared `serialized_toolchain_use` fixture. It holds that same lock through
`ensure_toolchain_ready` and the complete action invocation; the toolchain
sanitization smoke also retains it through both explicit rustup installs. Keep
locking at this outer boundary: adding another acquisition inside the runner or
preparation callback would deadlock. Pure discovery and ownership checks do not
install toolchains and need no additional lock. The existing fallback without
`fcntl` remains unchanged.

`test_support/packaging_environment.py` overlays frozen package inputs on
explicitly captured controls and leaves both mappings unchanged. A fixture can
combine Plumbum and fresh process values before capturing that mapping at its
composition root. `PackagingEnvironment` groups its immutable snapshot with an
executable lookup bound to the captured `PATH`. `package_project` copies only
the explicitly captured controls for the nFPM scope, preserving its provisioned
`PATH` without changing the parent process. It does not read or enter Plumbum's
ambient environment. The native `run_package_child` boundary supplies the
complete environment to `subprocess.Popen`, so Plumbum cannot reintroduce
ambient-only values. Tool lookup uses the captured lookup callable; environment
values stay out of command arguments and logs. A fixture needing Plumbum-only
controls must capture them at its edge. `PackagingRequest` groups package
metadata and requested output formats.

The facade's `package_project(project, build, environment=..., request=...)`
returns immediately for an empty format request. A nonempty request requires a
frozen target before it deletes previous outputs or provisions nFPM. Every
package input is applied explicitly to its child, overriding exported process
inputs while retaining the scoped nFPM `PATH`. The permission-checking test
copies a borrowed executable into a test-owned target before changing its mode.
Success and failure cases retain the borrowed file's bytes and mode; this is a
harness ownership guarantee, not product restoration.

`test_support/nfpm_installation.py` owns release asset naming, checksum
verification and the provisioned tool's `PATH` scope. The facade's
`packaging_project(process_environment=...)` composition factory captures the
supplied mapping for a lazy `NFPM_VERSION` provider used by both fixture
suites. Later changes to the caller's mapping cannot change that selection. The
project record carries this optional keyword-only provider through cloning. An
omitted provider selects the pinned release.
`ensure_nfpm(project_dir, version, process_environment=…, find_executable=…)`
accepts an explicit release or lazy provider, an isolated mutable environment
mapping and an executable lookup. It supplies the selected version, host
information and command callbacks to the release helpers. An existing
executable bypasses version selection and provisioning. The four checksum
exception types are described below. Download, extraction and installation
errors otherwise retain their original command or filesystem failure types.

`test_support/polythene_support.py` owns the container root filesystem lifetime.
`PolytheneOperations` supplies three callbacks for command output, isolated
execution output and optional registry refresh. `run_polythene` passes the
Polythene options and arguments to the caller's command runner and converts
`subprocess.CalledProcessError` into Plumbum's `ProcessExecutionError`.
`rootfs_scope(polythene, image, *, refresh_registry_image, operations)` pulls
an image into an owned temporary store, checks execution with `true`, and
yields its UID and store path. The path is valid only inside that context.
Registry refresh, pull or execution failures of type `ProcessExecutionError` or
`subprocess.CalledProcessError` become `IsolationUnavailableError`, as does a
blank UID. Other failures propagate. The store is removed on normal exit and
failure. For an explicitly owned store, pass `temporary_directory_factory` in
`PolytheneOperations`; the factory returns a context manager yielding a store
string, and owns cleanup on every exit. Omitting it retains
`tempfile.TemporaryDirectory` and the existing three-callback constructor.
`probe_podman(*, executable, probe)` returns a `PodmanProbeResult` with an
explicit `PodmanProbeState`. An absent executable produces `ABSENT` without
running a process. A zero status produces `AVAILABLE`; another status produces
`NONZERO` and retains its exact code. `OSError`, `ProcessExecutionError` and
`ProcessTimedOut` produce `FAILED` with the original exception object. Other
exceptions propagate. Packaging tests keep the runtime optional and include the
result's diagnostic in their skip reasons, so absence, a nonzero status and a
timeout or I/O failure remain distinguishable. The module-scoped
`require_deb_package_tools` and `require_rpm_package_tools` fixtures perform
capability checks only when an integration test requests them. Importing the
packaging helper performs no executable lookup or Podman process invocation.
Unsupported platforms and missing host tools skip before probing the runtime.

The facade wrappers `polythene_cmd`, `polythene_exec` and `polythene_rootfs`
provide these operations to action-local fixtures.
`test_support/polythene_facade.py` binds its wrappers to a frozen dependency
record containing the command runner and registry refresh callback. Rootfs
handles retain their own facade's runner. Construct a new facade to inject test
callbacks instead of changing module globals. Keep every isolated command
inside the rootfs context, and finish all build/package children before their
source scope closes. The direct shared-support tests exercise callback and
cleanup boundaries using authored doubles, so they require no working container
runtime.

The `rust-build-release` suite keeps target discovery and child runners in
`_smoke_support.py`. Build cases, packaging-scope contracts and capability
selection tests live in separate collected modules. The `test_smoke.py` facade
retains its helper exports for existing imports. Target discovery receives
runtime and linker availability through the support module's probes, which the
direct unit tests replace without launching builds.

#### Cross-target smoke-test prerequisites

The Linux cross-target smoke test requires Docker or Podman on a Linux host.
Windows GNU targets require a matching MinGW linker. The AArch64 target checks
for `aarch64-w64-mingw32-gcc` or Zig. The smoke tests skip a cross-target case
when its required runtime or linker is unavailable.

Packaging build children receive `CROSS_CONTAINER_ENGINE=podman` explicitly. The
`rust-build-release` smoke-test `run_script` helper passes the Plumbum
environment and captured process environment to the shared child-environment
builder. Process values override Plumbum values, and the fixture then sets the
frozen target root. This helper supplies no container-engine default or
override, so an inherited `CROSS_CONTAINER_ENGINE` value is preserved; when it
is absent from both mappings, the variable remains unset.

The separate `test_toolchain_sanitize.py` helper starts its child mapping with
`CROSS_CONTAINER_ENGINE=docker`, overlays Plumbum's environment, then overlays
the captured process environment, and finally sets the frozen target root.
Therefore a Plumbum value overrides the Docker default, and a process value
overrides both. Both helpers leave their source mappings and the parent
environment unchanged.

#### nfpm fixture installer

The packaging test helper uses nfpm `v2.44.1` by default. `NFPM_VERSION` can
select another release through the fixture factory's lazy provider. Direct
installer callers use the pin unless they supply a release or provider. The
installer downloads the matching platform asset and checksum manifest, verifies
the archive's SHA-256 digest, and only then installs the binary in the
project-owned tools directory. It raises `ChecksumDownloadError` or
`ChecksumReadError` when the manifest cannot be obtained,
`ChecksumManifestEntryMissingError` when the asset is absent from the manifest,
and `ChecksumMismatchError` when its digest differs. The asset name is selected
from explicit host OS and architecture values. Unsupported values retain the
existing Linux and x86_64 fallback mapping.

The shell-only probes have a ten-second timeout. The real offline Cargo probe
has no local deadline because waiting for a package-cache lock or a shared
compiler slot can take longer than the build itself. On managed hosts, inspect
`build-limits-status` out of band when progress appears to stop. Leave healthy
queued builds running. If the supervisor reports a fault requiring
intervention, send its complete status output to the host operator. Hosted runs
retain their workflow job timeouts.

### Nested `setup-rust` Cache Passthrough

The `cache-provider` and `use-sccache` inputs exist only to reach the nested
`setup-rust` step; this action neither restores nor saves a cache. Keep the
forwarding verbatim (`${{ inputs.cache-provider }}` and
`${{ inputs.use-sccache }}`) rather than deriving a value, so the nested action
remains the single place that decides what each mode disables. The "Validate
cache provider" step duplicates the nested guard on purpose: it runs before
toolchain setup, so a typo fails in seconds instead of after a toolchain
install. When the accepted provider names change, update both manifests and
their guards together.

The nested pin is a `main` revision rather than the `setup-rust-v1` tag,
because that tag predates the cache inputs. When bumping it, confirm the target
revision still declares `cache-provider` and `use-sccache`, update
`EXPECTED_SETUP_RUST_SHA` in
[`test_setup_rust_reference.py`](../.github/actions/rust-build-release/tests/test_setup_rust_reference.py)
in the same change, and prefer the tagged commit once `setup-rust-v1` moves
past the current pin.

The current pin is a bootstrap: it names the head of the pull request that adds
the shared `unzip` fallback to `install_binstall.sh`, because the Windows
gnullvm job installs cargo-binstall through this reference and fails without
it. A follow-up repins to that pull request's merge commit once it lands.

The current `rust-build-release` pin also carries two uv-cache prune controls:
its `setup-uv` step sets `prune-cache: true`, and it runs restore-time
`uv cache prune` after its Setup uv step (and the caller's earlier Install uv)
but before the first uv script. The nested action owns its setup and save
lifecycle, but can inherit the caller's restored cache directory; pruning that
restore prevents reuse of interpreter-bound environments created by a different
Python patch version. Without these controls, a cached Windows launcher can
exit 103 because it did not find its executable.

### RUSTFLAGS Export

Both `setup-rust` and `rust-build-release` expose a `rustflags` input, but they
wire it differently. `setup-rust` forwards the input straight through to each
of its three `actions-rust-lang/setup-rust-toolchain` invocations, so what
happens to an inherited `RUSTFLAGS` is that nested action's decision.
`rust-build-release` instead exports the value itself, in an "Export caller
RUSTFLAGS" step that runs _before_ its own pinned nested `setup-rust` step (see
`.github/actions/rust-build-release/action.yml`), so that step's
`setup-rust-toolchain` — which only applies its `-D warnings` default when
`RUSTFLAGS` is unset — defers to the caller's value. The design rationale for
this split lives in section 3.1.3, "Caller-Controlled `RUSTFLAGS`", of the
[Rust Build and Release Pipeline design](rust-build-release-pipeline.md); the
caller-facing usage is in the [users' guide](users-guide.md). This section
covers the implementation detail a maintainer needs to change the export step
safely.

#### Precedence guard

The export step is skipped entirely by `if: inputs.rustflags != ''`, but even
when it runs it must not clobber a `RUSTFLAGS` the caller already exported. It
guards with `[[ ${RUSTFLAGS+x} ]]`, which is true whenever `RUSTFLAGS` is set,
including to the empty string, so an inherited value — empty or not — always
wins over the input. `setup-rust` has no equivalent guard; forwarding the empty
string to it leaves `RUSTFLAGS` alone only because `setup-rust-toolchain`
treats an empty forwarded value as "unset".

#### Bash 3.2 compatibility

`[[ ${RUSTFLAGS+x} ]]` is used rather than the more idiomatic
`[[ -v RUSTFLAGS ]]` because `-v` needs Bash 4.2 and macOS runners ship Bash
3.2, which cannot parse that conditional primary. Both forms treat an inherited
empty value as set. Keep this constraint in mind for any future edit to this or
similar shell fragments in the two actions: parameter expansion of the
`${NAME+x}` form, not `-v`, is the portable way to test "is this variable set".

#### `GITHUB_ENV` heredoc safety

The step writes `RUSTFLAGS` to `GITHUB_ENV` as a heredoc rather than a plain
assignment because the value may contain newlines. The delimiter is derived
from 16 random bytes (`od -An -N16 -tx1 /dev/urandom`) and checked against the
value with `grep -qxF` before use. If a value contained the delimiter on a line
of its own, that line would close the heredoc block early, and whatever
followed would be read back by the runner as further environment-file commands
— an injection route, not just a formatting bug. The step retries with a fresh
candidate up to three times and fails the step, rather than writing an unsafe
delimiter, if all three collide.

#### RUSTFLAGS export observability

The step logs three kinds of event, all to `stderr`:

- deferral to an inherited value ("RUSTFLAGS already set; leaving the
  inherited value in place");
- each delimiter-collision attempt, numbered out of the fixed retry budget
  ("RUSTFLAGS delimiter attempt `N` of 3 collided with the value; retrying");
- the successful export, also numbered ("RUSTFLAGS exported from the
  rustflags input on attempt `N` of 3").

It deliberately never logs the `RUSTFLAGS` value itself or a colliding
delimiter candidate: a candidate only collides because the value contains it as
a substring, so echoing the candidate would leak a line of the caller's
`RUSTFLAGS` into the CI log.

#### RUSTFLAGS export testing

`.github/actions/rust-build-release/tests/test_rustflags_export.py` extracts
and runs the export step's shell fragment under bash. It covers the precedence
guard (including an inherited empty value), the heredoc round-trip for
adversarial payloads via Hypothesis properties, the delimiter-collision retry
and give-up paths (using a stubbed `od` to make a collision reachable), and
that neither the value nor a colliding candidate reaches the log.
`.github/actions/rust-build-release/tests/test_manifest_input_step.py` checks
the manifest's declared shape instead: the `rustflags` input's empty default,
the export step's `if` condition and `RBR_RUSTFLAGS` wiring, the
`${RUSTFLAGS+x}` guard's presence in the run script, and that the export step
precedes toolchain setup.

## Dependabot auto-merge commit audit

`workflow_scripts/dependabot_automerge.py` decides whether a Dependabot pull
request may merge unattended. Since 2026-09-06 that decision includes who wrote
each commit on the branch, and the helper is split into seven modules so that
no one of them carries several concerns.

| Module                       | Owns                                              |
| ---------------------------- | ------------------------------------------------- |
| `dependabot_automerge.py`    | The run: orchestration, the mutations and the CLI |
| `dependabot_github.py`       | The GitHub transport boundary: reading and paging |
| `dependabot_commit_audit.py` | Reading commit authorship, and the rule over it   |
| `dependabot_decision.py`     | The snapshot and the eligibility rules            |
| `dependabot_report.py`       | The `key=value` lines, notices and warnings       |
| `dependabot_merge_state.py`  | GitHub merge state and its four classifications   |
| `dependabot_queries.py`      | The GraphQL documents                             |

`dependabot_decision.py` writes nothing and calls nothing: every function is a
value in and a value out, so a rule can be exercised without a response, a
runner or a captured stream. `judge` is the one to reach for: it returns both
the decision and the node ID of any auto-merge request that should be
withdrawn, as a single `Judgement`, because whether to withdraw is meaningful
only alongside the decision that declined the branch. Saying the decision out
loud is `dependabot_report.py`, the only one of the two that imports `output`,
and every notice and warning lives there, including the one that explains a
withdrawal.

The withdrawal path shows the split at its narrowest. `judge` decides and
executes nothing; `_disable_automerge` executes and decides nothing;
`emit_withdrawal_notice` and `emit_decision` say what happened. What is left in
`_stop_unless_eligible` is the order the three go in.

### Where the GitHub shape stops

`commit_page` is the only function that knows the GraphQL shape
(`commits.nodes[].commit.authors.nodes[].user.login`). It translates one page
into `CommitRecord` values, returning None as the explicit unavailable result,
and everything downstream reads those. Keeping the adapter and the rule apart
is what lets the rule be exercised without a GitHub response in the way, and
what stops a schema change from quietly meaning a different rule.

| Type            | Role                                                                                  |
| --------------- | ------------------------------------------------------------------------------------- |
| `CommitRecord`  | One commit as the rule sees it: `oid`, the credited `authors`, and `authors_complete` |
| `CommitPage`    | One page of `CommitRecord` values plus the cursor for the next                        |
| `ForeignCommit` | A commit that failed the rule, with the author to name in the notice                  |
| `CommitAudit`   | The branch-wide outcome: `readable`, and the `foreign` commits                        |

`foreign_commits` holds the rule itself, over `CommitRecord` values alone:
every credited login must be in `DEPENDABOT_LOGINS`, and the credit list must
have been read to its end. `audit_whole_branch`, in `dependabot_github.py`,
pages the connection to its end before applying this rule, and is the
production path.

The former `audit_commits` wrapper has been removed. Use `commit_page` to parse
one GraphQL page, `foreign_commits` to apply the authorship rule, and
`audit_whole_branch` for the production whole-branch read and audit.

### The GitHub transport boundary

`dependabot_github.py` is the only module that talks to GitHub on the read
path. It owns four things:

| Name                 | Role                                                                         |
| -------------------- | ---------------------------------------------------------------------------- |
| `GraphQLQuery`       | The call signature every reader takes: token, document, variables            |
| `PullRequestRef`     | Where a pull request lives: `owner`, `repo`, `number`                        |
| `fetch_pull_request` | One pull request read into a `PullRequestContext` the decision layer accepts |
| `audit_whole_branch` | The commit connection paged to its end, returning a `CommitAudit`            |

Every reader here **requires** its `GraphQLQuery` and defaults none. Choosing
the live client is `main`'s job in `dependabot_automerge.py`, which builds one
`LiveRun` holding the token, that call and the run's configuration. `LiveRun`
then travels to the initial read, each merge-state retry refresh, the
auto-merge withdrawal, and the arming and merge mutations alike, so the three
values that go everywhere together are one parameter rather than three. Nothing
below `main` reaches for a client of its own.

That rule is what makes the boundary testable rather than merely tidy: a
fallback to the module-global client is invisible while a test patches that
global, because the run still passes and the argument it was handed is silently
unused on whichever path fell back. `test_dependabot_graphql_injection.py`
poisons the module global and supplies the call as an argument, so any such
fallback raises and names itself; it also asserts on `fetch_pull_request`'s
signature that the default has not come back.

### The two fields on `PullRequestContext`

- `foreign_commits` defaults to `()`. A non-empty value makes `evaluate`
  return `skipped` with `foreign-commit:<sha>`.
- `commits_readable` defaults to `True`. `False` means the check did not run,
  so eligibility rested on the pull request's author alone; `emit_decision`
  logs a warning saying so.
- `head_oid` is the commit the audit read. Every merge mutation names it as
  `expectedHeadOid`, so GitHub refuses to act on a head that moved in between.
- `commit_pages_read` and `commits_audited` record what the audit reached.
  `automerge_commit_audit=clean` says the same thing whether one page or four
  were read, so a paging fault would look exactly like a short branch; the
  counts are what make the difference visible. They are counts rather than
  identifiers, so the lines stay countable.

The dry-run path sets `commits_readable=False` explicitly, because the event
payload carries no commit list. Leaving the default would have the dry run
report `automerge_commit_audit=clean`, claiming a check that was never made in
the one output meant to be counted.

### Fail open, fail closed

The two are deliberately not symmetrical.

- **An absent commit list fails open.** A query change that stopped returning
  commits would halt every consumer's auto-merge at once, which is worse than
  the failure this prevents. `commits_readable` is what keeps that loss visible
  rather than silent.
- **A truncated credit list fails closed.** That commit is visible and merely
  unread to the end, so it is reported foreign with `UNREAD_CO_AUTHOR` named in
  place of the author who could not be seen.
- **A commit crediting nobody fails closed.** An empty author tuple has no
  login outside `DEPENDABOT_LOGINS`, so a rule that only looked for outsiders
  would find nothing to object to and certify a commit it has no evidence
  about. Both the adapter and `foreign_commits` guard this, the second so the
  invariant holds wherever a `CommitRecord` came from.

### Paging and its ceiling

`COMMIT_PAGE_SIZE` and `AUTHOR_PAGE_SIZE` are both 100. The commit connection
is followed to its end because a connection read to its page size and no
further looks complete while hiding everything past the limit.
`MAX_COMMIT_PAGES` bounds that loop at 50 pages, and a branch beyond it is
reported unreadable rather than followed indefinitely. `PullRequestRef` carries
the owner, repository and number through that path as one value.

### Binding the merge to the audited head

An audit that does not bind the merge is advice. A push can land between
reading the commits and arming or performing the merge, and GitHub makes no
head-match check unless the mutation names `expectedHeadOid`. Both mutations
name `PullRequestContext.head_oid`, so a moved head is refused rather than
merged; the push that moved it starts its own run, which audits the new head. A
response carrying no head at all is refused for the same reason.

### Withdrawing an armed request

`_stop_unless_eligible` reports the decision through `emit_decision` and, when
the branch is foreign and auto-merge is already armed, calls
`_disable_automerge` before doing so. GitHub keeps an auto-merge request alive
across a push, so declining to arm one is not enough on its own. Those runs
report `status=cancelled` rather than `skipped`, because the run changed the
pull request rather than merely declining to act on it. Withdrawal is scoped to
the foreign-commit case: a branch skipped as a draft or for a missing label
keeps its armed request.

The same function runs again after `_refresh_merge_state`, since that refresh
refetches the pull request and therefore refetches its commits. A push landing
inside the retry window is visible in the refreshed snapshot and nowhere else.

Consumers upgrading to the next major tag should read
[Migrating to the audited Dependabot auto-merge](./migrating-to-audited-dependabot-automerge.md).

### Tests

Five files, because a scripted GitHub, a behavioural suite, a set of
properties, a boundary contract and a snapshot of everything a run writes are
five things:

- `dependabot_graphql_double.py` is the scripted GitHub. It answers with a
  branch of a given shape, spread over pages, with or without an armed request,
  and can answer differently on the second fetch so a push inside the
  merge-state retry window is describable. `build_graphql` returns that call
  for a test to pass as an argument; `install_graphql` is the same call put on
  the module global instead.
- `test_dependabot_commit_audit.py` drives the production path: a foreign
  commit on the second page, a truncated credit list, a commit crediting
  nobody, the page ceiling, both merge mutations naming the audited head, a
  withdrawal, and the skip that must not withdraw.
- `test_dependabot_audit_rule.py` states the rule's invariants as Hypothesis
  properties over arbitrary branches, since a loop that stops at the first
  offender or skips the commit after a match passes any handful of examples. It
  restates the rule rather than importing it, so two readings are compared
  rather than one reading with itself.
- `test_dependabot_graphql_injection.py` holds the boundary to its contract.
  It poisons the module-global client and supplies the call as an argument, so
  arming, withdrawal and direct merge each prove they used what they were
  given, and asserts that `fetch_pull_request` still defaults no call.
- `test_dependabot_report_snapshots.py` pins the whole of what a run writes:
  the `key=value` block, the foreign-commit notice, the unreadable-commit
  warning and the withdrawal notice. Every other test asserts on the one line
  it cares about, and so passes while a neighbouring line is renamed or
  dropped; dropping `automerge_commit_pages_read` fails four of these.

## Runner placement and job ceilings

Two decisions sit in every job header here, and both disappear from view once
the workflow is green: which runner the job takes, and how long it may take it.
Five modules under `tests/workflows/` hold the answers and fail when a workflow
drifts from them, one per responsibility:

<!-- markdownlint-disable MD013 -->
| Module                        | What it holds                                                                                                    |
| ----------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `test_runner_placement.py`    | Which runner each Linux lane takes, the exemptions that name a reason, and the lanes that must stay on Linux.    |
| `test_job_ceilings.py`        | The tier each job belongs to, and the ceiling that tier carries.                                                 |
| `test_fork_fallback_guard.py` | The fork fallback, and which lanes are excused it because they skip forks instead.                               |
| `test_check_names.py`         | That a matrix job's reported name is stable across both arms of the fallback.                                    |
| `test_runner_declarations.py` | That `runs-on`, and each matrix dimension it references, parses to one line.                                     |
| `test_ci_step_platforms.py`   | That each platform-specific step in `ci.yml`'s matrix leg is confined to its platform by a `runner.os` conjunct. |
<!-- markdownlint-enable MD013 -->

They share `_workflow_reading.py`, which is not collected: it holds the
validated YAML readers, so a workflow whose shape has drifted fails at the
boundary with the file named rather than reaching an assertion as something
unchecked. The placement policy (the label vocabulary, the exemption mappings
and the caller jobs) lives beside it in `_workflow_policy.py`, which reads no
file, and `_workflow_reading.py` re-exports it so each contract reads one
module. A change of policy therefore never touches the reading boundary. Every
job entry is checked to be a mapping as well, so a scalar job fails at the
boundary rather than at a reader's `.get()`. It lists and loads through
`workflow_yaml`, the boundary the other workflow contracts use: the listing
matches suffixes in any case and raises on a directory it cannot read, and the
loader refuses a duplicate key. A workflow whose `jobs` is absent, null or
empty is refused too, because every rule would pass it by inspecting nothing.
Each reader takes the workflows directory as an argument, defaulting to
`.github/workflows`, so its refusals are tested against files a test writes.

### Where Linux work runs

Linux work runs on `ubicloud-standard-2`. Windows and macOS legs stay on
GitHub-hosted runners, because Ubicloud offers neither. `ci.yml`'s
`act-workflows` job runs on `ubuntu-latest` for every event: it is not a
required check, nothing depends on it, the act lane needs Docker, and hosted
minutes are free on a public repository. `ci.yml`'s `coverage` job stays on
Ubicloud because it restores the ratchet baseline that `coverage-main.yml`
saves to the Ubicloud cache store, which a hosted reader cannot see.

The short self-tests that are not required checks run on `ubuntu-latest` for
every event: the `install-makeutil`, `install-mdtablefix`, `install-whitaker`,
`setup-rust` clang/lld and mold, coverage watchdog (its
`terminates-an-overrunning-cargo` job) and cold-runner uploader lanes. Nothing
waits on them and hosted minutes are free on a public repository. The watchdog
lane therefore has no runner-mapping rule. The sccache wrapper and proxy lanes
stay on Ubicloud.

For the other per-action self-tests Ubicloud is the point rather than a saving.
A self-test is the only place an action meets a real runner, and the runners
that consume these actions are Ubicloud. An action proved only on GitHub's
image is proved somewhere nobody ships: the image differs, the cache service
differs, and the difference is exactly what a self-test exists to find.

Start at `ubicloud-standard-2` and move to a larger shape only on measured disk
or wall-time evidence from a run in this repository. The larger labels are
deliberately absent from the contract's recognized set, so adopting one is a
change to this guide and to that set rather than a one-line edit nobody reads.

### Forks

A fork's pull request cannot obtain an Ubicloud runner. Left alone it would
queue, and the job ceiling does not end that wait: `timeout-minutes` limits a
job's running time, not its time in the queue, and GitHub lets a job wait for a
runner for up to 24 hours. An external contribution would lose its Linux CI and
might not learn so for a day. A lane a fork's pull request can reach therefore
selects its label from the head repository. A pull request Dependabot opened
takes the same hosted arm: hosted minutes cost nothing on a public repository,
and Dependabot opens many pull requests, which therefore run on the hosted pool
without Ubicloud's cache store. The condition tests the pull request's author,
not `github.actor`, because the actor is whoever triggered the run, so a person
pushing to a Dependabot branch would flip the runner:

```yaml
runs-on: >-
  ${{ (github.event.pull_request.head.repo.fork
  || github.event.pull_request.user.login == 'dependabot[bot]')
  && 'ubuntu-latest' || 'ubicloud-standard-2' }}
```

On every other event `github.event.pull_request` is absent, so both properties
are empty strings (falsy) and the expression yields the Ubicloud label and a
push, dispatch or tag lane is unaffected. A lane with no `pull_request` trigger
names the label outright, because no fork can reach it and the expression would
be decoration.

Falling back rather than skipping is the point. A guard that skips leaves a
fork with no Linux CI at all, which is a worse answer to the same problem. The
exceptions are the lanes a fork could not usefully run at all.
`test-ubicloud-sccache-proxy.yml` proves that sccache reaches Ubicloud's cache
proxy, and that `setup-rust` selects the proxy on its own, neither of which a
GitHub-hosted runner can show, so a fallback would leave both jobs green and
proving nothing. `test-codescene-parser-proof.yml`, the service-touching half
of the uploader's proof, is dispatch-only from main, so no fork reaches it and
it names the Ubicloud label outright. The proxy lanes skip a fork's pull
request instead, and so stay on Ubicloud for Dependabot, whose pull requests
are same-repository ones (each carries a `dependabot-runner: exempt` comment
saying so), and `FORK_FALLBACK_EXEMPTIONS` records why while
`test_a_fork_skipping_lane_really_skips_forks` checks the guard is actually
there.

A lane may write that guard either way round: excluding pull requests with
`github.event_name != 'pull_request'`, or naming the event it does serve with
`github.event_name == 'workflow_dispatch'`. Both are read as arms no fork can
reach, and both are written out in full rather than matched by shape, because
`github.event_name == 'pull_request'` looks the same and means the opposite.
Neither stands alone: an arm requiring the head-repository comparison has to be
present, or the lane never runs on a pull request at all and has stopped
proving what the exemption was granted for.

The contract parses the expression rather than comparing it as a string, so
each part is asserted on its own: the field path exactly, the fork arm as the
hosted label, the other arm as the Ubicloud one. An expression it cannot parse
is treated as a Linux lane and fails, rather than being waved through as
something it does not recognize. That matters more than it looks: keying on a
sibling field such as `head.repo.private` changes which pull requests fall
back, and an earlier draft of the contract let exactly that mutation past by
concluding the lane was no longer a Linux lane at all.

Ten kinds of Linux job stay GitHub-hosted, each recorded with its reason in
`HOSTED_LINUX_EXEMPTIONS`:

| Job                                                                                                                                                                                                 | Why it stays hosted                                                                                                                                                                       |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test-export-ubicloud-cache-credentials.yml::refuses-a-github-hosted-runner`                                                                                                                        | The job proves the action fails closed against a real GitHub-hosted cache endpoint. On Ubicloud that endpoint is the one the action accepts, so the job would pass while testing nothing. |
| `test-setup-rust-sccache.yml::exports-the-wrapper` and `::refuses_a_missing_ubicloud_proxy`                                                                                                         | They prove `setup-rust`'s GitHub-hosted arm and that `expect-cache: ubicloud` fails where there is no proxy. On Ubicloud the action selects the proxy, so both would test the other arm.  |
| `mutation-cargo.yml` and `mutation-mutmut.yml`                                                                                                                                                      | Scheduled, never developer-blocking, and free on public-repository minutes.                                                                                                               |
| `test-fresh-consumer.yml::fresh-consumer`                                                                                                                                                           | The design runs the fresh-consumer check on free hosted runners, in a small job that no required check waits on.                                                                          |
| `delayed-pr-comment.yml::delay_and_comment`                                                                                                                                                         | The job sleeps for up to 345 minutes and posts one comment. Nothing waits on it, and a paid runner would bill for the whole sleep.                                                        |
| `dependabot-automerge.yml::automerge`                                                                                                                                                               | A delayed-comment lane that waits on other checks rather than computing anything.                                                                                                         |
| `test-generate-coverage.yml::test-generate-coverage-out-no-suffix`                                                                                                                                  | The act fixture for `generate-coverage`'s `out` step, never run by GitHub. The harness maps only `ubuntu-latest`, so the Ubicloud label would leave act running no step.                  |
| `ci.yml::act-workflows`                                                                                                                                                                             | Not a required check and nothing needs it; the lane runs act in Docker, which a hosted runner provides.                                                                                   |
| Short self-tests that are not required checks (the `install-makeutil`, `install-mdtablefix`, `install-whitaker`, `setup-rust` clang/lld and mold, coverage watchdog and cold-runner uploader lanes) | Nothing waits on them, so they take the free hosted runner.                                                                                                                               |
| Caller jobs that only `uses:` another workflow                                                                                                                                                      | They occupy no runner of their own.                                                                                                                                                       |

`ubuntu-24.04-arm` is recognized alongside `windows-11-arm`, as a GitHub-hosted
Arm label outside the Linux placement rule. The rule concerns x86_64 work, and
no Ubicloud Arm shape has been measured. `test-setup-rust-mold.yml` uses it for
the one leg that proves the aarch64 mold archive on real Arm hardware. Its
x86_64 leg is GitHub-hosted too, and both legs carry platform-word names so
that no check name depends on the runner.

Because the label sits outside the placement rule, that rule cannot see a Linux
job move onto it. `HOSTED_ARM_LINUX_JOBS` names the jobs allowed to use it,
each with a reason, and `TestHostedArmLinuxLanes` fails for any other job that
can reach the label and for an allowance whose job has gone or left the label.

An exemption whose job has been renamed or deleted fails the contract. That is
deliberate: without it the mapping accumulates permissions for jobs that no
longer exist, and the next job to take one of those names inherits a decision
nobody made about it.

Step conditions select a platform with `runner.os`, never by naming a runner
label. Fourteen conditions in `ci.yml` once read
`matrix.os == 'ubuntu-latest'`. Changing the label would have switched off
formatting, spelling, Markdown lint, diagram validation and the whole lint
target on the only leg that runs them, leaving a green job that did almost
nothing.

### What a job is called

A required status check is matched by name, so a check name that moves takes
every required context with it. A matrix job with no `name:` gets one composed
from its matrix values, which means the runner label lands in the check name.
Under the fork fallback that label is not even constant: the Linux leg of
`python-tests` reports as `python-tests (ubicloud-standard-2)` for an internal
pull request and `python-tests (ubuntu-latest)` for a fork's. No required-check
list can hold a name that depends on who opened the pull request.

So every job whose runner comes from its matrix declares a `name:` keyed on a
platform word:

```yaml
name: build-release (${{ matrix.platform }}, ${{ matrix.target }})
runs-on: ${{ matrix.runner }}
```

`matrix.platform` is the runner's platform word rather than the target's
operating system, and it is the same on both arms of the fork fallback.
`matrix.target` stays in the name because it is what distinguishes one leg from
another and nothing about the runner decides it.

`test_no_job_name_interpolates_its_runner` refuses a name that interpolates the
matrix dimension supplying `runs-on`, that writes a runner label out in full,
or that reaches for a `runner.*` context.
`test_a_matrix_runner_job_declares_its_own_name` refuses the absent `name:`
that would compose one anyway. The reader is asserted in both directions: a
name carrying `matrix.target` beside the platform word passes, and a
hypothetical `ubuntu-latest-arm64` is not read as `ubuntu-latest`.

Renaming these jobs changes the required contexts in `main-required-checks`,
which is a repository setting rather than a file in the tree. Ten contexts move
when this rule is applied here, and a branch carrying the rename is blocked
until they do.

### A folded expression that keeps its line break

The fork fallback is written as a folded scalar, and folding only joins lines
that share the first line's indent. A continuation indented deeper keeps its
break, so this:

<!-- folding-counter-example: this snippet is deliberately broken -->

```yaml
runs-on: >-
  ${{ github.event.pull_request.head.repo.fork
     && 'ubuntu-latest' || 'ubicloud-standard-2' }}
```

parses to a value with a newline in the middle of the expression. GitHub
evaluates it regardless, so a green run says nothing about it, and all
twenty-five fork fallbacks on this branch were written that way before
`test_no_runner_declaration_carries_a_line_break` read them from the parsed
document. Keep the continuation at the same indent as the line it continues.
Only `runs-on` and the matrix dimensions it references are read. A multi-line
value in some other dimension, such as a script body, selects no runner, so it
is left alone. `runs-on` is read in all three of its forms: a label, a sequence
of labels, or a `group`/`labels` mapping. Any other shape is refused. A
dimension counts as referenced whether it is written `matrix.os` or
`matrix['os']`.

### How long a job may take

A job without `timeout-minutes` inherits GitHub's six-hour default. That is not
a budget anybody chose; it is the absence of one, and it turns an overrun into
six hours of a runner and no diagnosis. Every job this repository owns carries
a ceiling from one of five tiers, each sized from run history rather than from
a round number that looked safe.

| Tier      | Minutes | What it covers                                                                   | Longest observed                  |
| --------- | ------- | -------------------------------------------------------------------------------- | --------------------------------- |
| Assertion | 10      | Checkout, run an action, assert its outputs. No release archive, no compilation. | 13 s                              |
| Install   | 15      | Downloads and verifies a pinned release archive.                                 | 5 min 40 s (Windows Whitaker leg) |
| Build     | 20      | Cross-compiles the toy application.                                              | 4 min 36 s (a Windows leg)        |
| Suite     | 20      | Runs the Python suite uninstrumented.                                            | 12 min 45 s                       |
| Coverage  | 30      | Runs the same suite under `generate-coverage`.                                   | 6 min 53 s                        |

The figures come from the five most recent successful runs of each workflow as
of 2026-09-15, measured as job busy time, which excludes queueing. The headroom
is deliberate and uneven: the assertion tier sits far above its measurement
because `ubicloud-standard-2` has half the vCPUs of a GitHub-hosted runner and
because a cold cache on a new store makes the first run of any lane
unrepresentative.

One job borrows a tier rather than being measured into one: `ci.yml`'s
`act-workflows` runs the act lane, whose ~13 minutes on an idle six-core host
plus a multi-gigabyte image pull is not a measurement of any run this
repository has taken. It takes the coverage tier, the widest, until a run
history exists to size it honestly.

These ceilings are the outermost of the four timers described under "Test
timeouts: four tiers, outermost last" in the users' guide. Nothing reaches
`cargo` under `generate-coverage` here through the _root-manifest_ route —
there is no root `Cargo.toml` — so for most lanes the watchdog and the two
nextest timers stay inert; see `tests/workflows/test_coverage_timeout_tiers.py`
for what happens to that if a root `Cargo.toml` ever appears.

One lane reaches cargo by the other route. `test-generate-coverage.yml`'s
`test-generate-coverage-out-no-suffix` is the act fixture for the
`generate-coverage` `out` step, and it names the fixture crate through
`cargo-manifest`, which is what makes the run real without a root manifest. It
is dispatch-only and never runs on GitHub, so its budget exists for act alone,
but the rule does not care who runs the lane: it carries
`cargo-wait-timeout: "240"`, which by the tier arithmetic below is 29 minutes,
and the coverage tier's 30 clears it. The lane also sets
`publish-artefact: ${{ !env.ACT }}`, so the archive step is suppressed under
act while the run itself proceeds.
`test_no_lane_reaches_cargo_without_stating_its_budget` holds every lane that
can reach cargo by either route to a stated budget.

### Changing a decision

`pytest.ini` names `tests/workflows` as a `testpaths` entry rather than listing
the modules inside it. A contract module is only a gate if something collects
it, and an enumeration exists to be forgotten: six modules here were never
listed, twelve of their assertions ran nowhere, and two contracts added in #480
were in the same state until they were added to the list.
`test_contracts_are_collected.py` keeps the enumeration from coming back.

`("delayed-pr-comment.yml", "delay_and_comment")` is in `CONSUMER_OWNED_JOBS`
rather than `JOB_TIERS`. Its running time is the caller's delay, up to 345
minutes, so no tier sized from run history applies; the workflow declares
`timeout-minutes: 355` itself, and `test_delayed_pr_comment.py` checks that it
stays above the delay cap and below GitHub's 360-minute limit.

Both the runner and the ceiling of every job are enumerated in the contract,
and a job in neither the tier table nor one of the two exclusion sets fails it.
So a new workflow cannot inherit both defaults quietly: adding one means saying
where it runs and how long it may run, with the measurement that says so.

### The suite runs once per platform

The coverage job is the only Linux test execution. `ci.yml` used to run the
pytest suite twice for every pull request, once uninstrumented in the
`python-tests` matrix leg and once under `generate-coverage`, at a measured
cost of 5 minutes 14 seconds a run for no information.
`tests/workflows/test_linux_suite_executes_once.py` holds both halves of the
rule, because forbidding the Linux run alone would be satisfied by deleting the
coverage run instead.

## `uv_gate`, the vendored uv helper

`uv_gate/uv_gate.py` is the canonical copy of a standard-library helper that
repositories vendor byte-for-byte as `scripts/uv_gate.py`. It implements the uv
robust-execution procedure: a cleaned environment, the global uv cache,
`UV_LINK_MODE=copy` across filesystems, offline gates, and one bounded online
step. It is a script rather than an action because a gate must not fetch its
own runner over the network that may be failing.

### The retry rule

The helper makes at most one online attempt, and only when uv's output proves a
missing cache entry, a missing managed Python or a Git source that is not
cached:

- `prepare` runs `uv sync --locked --offline`. On a `cache-miss`, an
  `offline-resolution`, a `missing-python` or a `missing-git-source` failure it
  runs one `uv sync --locked`.
- `tool` runs `uv tool run --offline` and, on the same four classes, warms the
  tool with one online run.
- `run` never goes online and never retries.
- Authentication failures, stale or missing locks, missing packages and
  revisions, and anything unrecognized are reported once and never retried.

`offline-resolution` exists because uv reports a stale lock offline as a cache
miss (`Because X was not found in the cache ... the network was disabled`). The
online `--locked` attempt then names the real cause, `stale-lock`, and the
helper never runs `uv lock`.

### Design decisions

- **Script, not action.** A gate must not fetch its own runner over a network
  that may be failing, so the helper is a single standard-library file that
  each repository vendors byte-for-byte as `scripts/uv_gate.py`. The concordat
  rule compares its digest with the canonical copy's.
- **Environment and cache.** The helper cleans inherited state (tokens, Git
  configuration, `BASH_ENV`, and the uv switches that override its policy),
  uses the global uv cache and selects `UV_LINK_MODE=copy` across filesystems.
- **Bounded retry.** One offline attempt, then at most one online attempt, and
  only after a `cache-miss`, an `offline-resolution`, a `missing-python` or a
  `missing-git-source` failure (see the retry rule above).
- **Narrow adapters.** `build_context` composes small steps: `_locate_uv`,
  `_query_cache_dir` (with a timeout), `_ensure_cache`, `probe_link_paths`
  (resolves paths, refusing on `OSError`), `needs_copy_mode` (a pure device
  comparison over resolved paths, with `device` injected) and `_with_git_shim`.
  Every environmental failure becomes a `GateError`.
- **Validate, then touch the world.** `validate_request` checks forbidden
  flags, the command and the tool pin with no environment or filesystem access.
  Only then does `build_context` query uv for the cache directory and compare
  devices.
- **uv's own output is passed through unchanged.** The helper needs uv's text
  to classify failures and does not rewrite it. uv masks credentials in the
  URLs it prints. The helper's own lines never carry a tool specification (only
  the package name, or "a git+ URL") and end with a bounded
  `uv-gate: metric uv-gate.<command>=<ok|failed|refused>` line.

### Changing the classification patterns

The patterns in `SIGNATURES` match output recorded from a real uv, kept under
`uv_gate/tests/fixtures/`. When uv's wording changes, record the new output,
update the fixture and the pattern together, and keep the black-box call-list
tests: they are what prove that no failure class gains a retry. After a change
to the helper, the digest every vendored copy must match changes too.

## Tested documentation examples

`tests/workflows/_doc_examples.py` provides `load_tested_examples`, which reads
the fenced examples of a published document so a test exercises the text
readers copy. Precede each fence immediately with
`<!-- tested-example: <identifier> -->`; a blank line between the marker and
the fence is allowed, other text clears the marker. Backtick and tilde fences
are both recognized, and a fence closes only on a fence of the same character
at least as long as the one that opened it. The loader raises `ValueError` for
an unmarked fence, an unterminated fence and a duplicate identifier. The
authoring rule is in
[the documentation style guide](./documentation-style-guide.md). The delayed PR
comment guide's caller example is the first user.

## Delayed PR comment workflow

`pr_number` and `delay_minutes` are declared as `string` inputs on the reusable
workflow, although callers type their dispatch inputs as `number`. A
number-typed dispatch input started through the API reaches a number-typed
`workflow_call` input as a string, and GitHub then fails the run at file level
before any job starts. The script validates the digits itself, so the type adds
nothing; `test_the_numeric_inputs_are_strings` keeps a change back to `number`
from passing. See [the workflow guide](./delayed-pr-comment-workflow.md). Its
act cases run through `test-delayed-pr-comment.yml`, a dispatch-only wrapper
that never runs on GitHub, because a valid run would post a real comment.

## `fresh-consumer` action contract

The action's one rule is that no input weakens the check: the toolchain,
resolver, incompatible-version policy, substituted archives, and canary all
come from the packaged manifest or are fixed in the code. Keep it so; estate
policy credits the check by this action's path.

The scripts keep decisions apart from the tools they use. Typed records
(`fc_records`) are made from Cargo's JSON at one boundary (`fc_metadata`).

| Module                                                       | Responsibility                                              |
| ------------------------------------------------------------ | ----------------------------------------------------------- |
| `fc_model`, `fc_records`                                     | Shared values and records.                                  |
| `fc_declaration`, `fc_graph`, `fc_changes`                   | Decisions on the table, the resolved graph and the changes. |
| `fc_toolchain`, `fc_metadata`, `fc_archives`, `fc_changeset` | Adapters for Cargo, Git, archives and the checkout.         |
| `fc_sources`, `fc_manifest`, `fc_consumer`, `fc_check`       | Finding libraries, writing consumers, building, reporting.  |
| `fc_summary`, `fc_admission`                                 | Rendering a report, and admitting archives against it.      |

_Table: Modules of `fresh-consumer`._

- Candidate archives are substituted by a `[patch]` on a temporary Git
  repository, never by path, so their lints are capped as a registry
  dependency's are.
- Cargo 1.100 silences the compiler's `unused_crate_dependencies` lint in
  favour of its own `unused_dependencies`, which it skips when a target is
  selected by name. The consumer therefore sets both and builds without target
  selection.
- Tests replace crates.io with a `local-registry` source through
  `Runtime.test_config`. No action input reaches it.
- `fc_changes.py` decides whether a pull request may skip the check, from the
  changes and package files that `fc_changeset.py` lists. Its verdict is skip,
  run or unknown; unknown runs. Keep every doubtful case off the skip side.
- Tests of decisions use the stand-in Cargo in `tests/fc_fakes.py`.
- `test_fresh_consumer_resolution.py` and `test_fresh_consumer_changes.py`
  drive real Cargo and Git. They need Git and a rustup-managed Cargo of 1.90 or
  newer, which `rustup which cargo` must name, and are skipped where there is
  none, and on Windows. They use a synthetic local registry, so they need no
  network.
- The pytest suite resolves with real Cargo but does not build. Whole checks
  run in `tests/e2e_fresh_consumer.py`, which the `test-fresh-consumer`
  workflow runs, so no timed test pays for a build.

## `report-scheduled-failure` action contract

`report` decides what to do from the step environment, a clock value and an
`IssueStore`, which holds the two functions that read and create issues and
comments. `main` supplies the real ones, which call `gh api`. Tests supply an
in-memory repository instead, so a test reads as a series of nightly results.

- **Two markers.** A hidden lane marker in the issue body finds the lane's
  issue. A hidden attempt marker in the issue or a comment stops one run
  attempt from being reported twice. Existing issues depend on both formats, so
  changing either one starts new issues.
- **Trust.** A marker counts only when GitHub Actions, or an owner, member or
  collaborator of the repository, wrote it. Otherwise a stranger on a public
  repository could capture or suppress the reports. People the owner trusts are
  not guarded against, and their permissions are not looked up.
- **Issue state.** `find_open_issue` checks it. The request also asks for open
  issues only, to keep the reply small.
- **Concurrency.** The caller's `concurrency` group stops two runs from both
  opening an issue. GitHub keeps one waiting job in a group and cancels an
  older one, so the documented caller lets only failed runs join.
