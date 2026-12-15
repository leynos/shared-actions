# Migration guide: v1.2.2 to v1.3.0

This guide covers one step: v1.2.2 to v1.3.0, the release that adds the
mutation environment preflight. The preflight checks, once and before any
mutant is enumerated, that the environment a mutation run will use satisfies
the requirements the repository declares. Adopting it is optional: a caller
that does not set `preflight: true` is unchanged. The release also moves the
`install-nixie` default Merman release, covered in section 8. It adds two
optional default-off inputs to `mutation-mutmut.yml`, covered in section 10.

## Who should read this

Read this if a mutation lane occasionally fails before it exercises a mutant: a
missing file inside `mutants/`, a build or import error after a long setup, an
external command that was never installed, or an unsupported native build.
Those failures share a cause, and the preflight names it before the run starts
rather than after the baseline.

Read it as well if you maintain a caller workflow, because the new optional
inputs sit on `mutation-mutmut.yml` and `mutation-cargo.yml` rather than on an
action the caller composes itself.

## Impact at a glance

| Priority           | Area                  | What to do                                                                                                |
| ------------------ | --------------------- | --------------------------------------------------------------------------------------------------------- |
| Optional           | Preflight input       | Set `preflight: true` in a mutation caller that should check its declared requirements                    |
| Optional           | Submodules            | Set `submodules: recursive` in a mutation caller that vendors a build-graph dependency as a git submodule |
| Optional           | Makefile parser       | Set `install-makeutil: true` in a mutmut caller whose baseline parses its Makefile (section 10)           |
| Optional           | Baseline environment  | Set `prepare-environment: true` when a mutmut baseline spawns its own `uv` or `python` (section 10)       |
| Required if called | Declaration           | Write the requirements in exactly one of `[tool.mutation-preflight]` or `.github/mutation-preflight.toml` |
| Required if called | Cargo interpreter     | Supply `project-python` when a mutated crate has Python bindings and the declaration names a native range |
| Review if enabled  | Sandbox paths         | Add an `also_copy` entry for every declared path mutmut does not copy by default                          |
| Review if enabled  | Required commands     | Make sure each `require_commands` name resolves on the job's `PATH`                                       |
| Review if enabled  | Native dependency     | Pin the revision `uv.lock` records and declare `supported_python` for the interpreter in use              |
| Review if enabled  | Declared checks       | Give each check its `cwd`, `env` and a test path written relative to `cwd`                                |
| Recommended        | Diagnostics           | Read the uploaded diagnostics directory while adopting, rather than only the job summary                  |
| Recommended        | Local runs            | Run the helper by hand until every phase reports `pass`, `skipped` or `unknown`                           |
| Required if called | install-nixie default | Check the Mermaid target against Merman 0.8.0, or pin `0.7.0` (section 8)                                 |
| Required if called | Linux glibc floor     | Use Ubuntu 24.04 (glibc 2.39, above the 2.38 floor) or pin a release needing glibc 2.35                   |

_Table 1: Obligations when moving from v1.2.2 to v1.3.0._

## 1. Enable the input

Before, the caller pins the release it runs today:

<!-- tested-example: mutmut-caller-before -->
```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-mutmut.yml@<pinned-sha>
```

After, it pins a reviewed revision that contains the new inputs, and turns the
preflight on:

<!-- tested-example: mutmut-caller-after -->
```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-mutmut.yml@<reviewed-sha>
    with:
      preflight: true
```

`<pinned-sha>` is the commit the caller pins today. `<reviewed-sha>` is a
reviewed commit of the same workflow that contains `preflight`, such as the
commit the v1.3.0 release tags.

Both reusable workflows take the same boolean input. The cargo lane also accepts
`project-python` when the mutated crate has Python bindings, so a declared
`native.supported_python` range is judged against the interpreter the bindings
are built and tested with.

Leave the input at its default until the declaration in step 2 is complete.
Setting it to `true` with no declaration is not an error, but it checks only
the interpreter and reports the requirement phases as `skipped`.

## 2. Write the declaration

Declare the requirements in `[tool.mutation-preflight]` in `pyproject.toml`, or
in `.github/mutation-preflight.toml` for a repository without a
`pyproject.toml`. Use one, never both: a checkout that declares in both places
is refused, so there is exactly one source of truth. An unknown key is refused
too, so a typo cannot read as a requirement that is being checked.

The schema, per-phase rules and tested examples are in
[Mutation environment preflight](mutation-preflight.md). In brief:

- `sandbox_paths` (mutmut only) names paths the `mutants/` copy must contain.
  A path mutmut does not copy fails unless an `also_copy` entry carries it.
- `also_copy` is mutmut's own `[tool.mutmut]` key. The preflight reads it to
  decide what the copy will contain; it is not a `[tool.mutation-preflight]`
  key. Hidden trees such as `.github/workflows` are copied only when named.
- `require_commands` names external commands the run invokes, optionally with
  the version each must report.
- `native` names a locked native dependency, the revision `uv.lock` must pin,
  and the interpreter range it supports.
- `checks` names bounded commands to run from a declared `cwd`, environment
  and import root.

The cargo lane refuses `sandbox_paths`, because cargo-mutants copies the whole
working tree.

## 3. Declare the checks a subprocess fixture needs

A fixture that shells out, or runs a nested pytest, depends on more than the
checkout: a working directory, an executable on `PATH`, an environment and an
import root. The preflight makes that contract explicit, because the copy
mutmut builds is not the checkout.

- Declare the command the mutation run itself uses, in list form such as
  `["uv", "run", "python", "-m", "pytest", "-q", "tests"]`, rather than a bare
  `python`. A bare name resolves only what the helper's environment has
  installed.
- Set `cwd` to the directory the command expects. A test path is written
  relative to `cwd`, not to the checkout.
- Put a relative `PYTHONPATH` in `env` when the fixture needs an import root.
  The environment is layered over the ambient one.
- Declare every file the command reads in `sandbox_paths`, and add the
  matching `also_copy` entry for anything mutmut does not copy by default.

On the cargo lane the whole tree is copied, so a check runs in the checkout
itself and needs no `sandbox_paths` entry.

## 4. Run it locally

The workflow sets the helper's inputs as environment variables. The same
variables run the helper by hand from a `shared-actions` checkout, with
`INPUT_REPOSITORY` pointing at the project:

<!-- tested-example: manual-run -->
```sh
INPUT_LANE=mutmut \
  INPUT_PROJECT_PYTHON=3.13 \
  INPUT_REPOSITORY=/path/to/project \
  uv run --script workflow_scripts/mutation_preflight.py
```

`INPUT_LANE` is `mutmut` or `cargo`. `INPUT_PROJECT_PYTHON` selects the
interpreter the project's range is judged against. `INPUT_OUTPUT_DIR` names
where the diagnostics are written and defaults to `mutation-preflight`. The
mutmut lane also reads `INPUT_MUTMUT_VERSION`, because the sandbox contract
belongs to the selected release.

## 5. Read the diagnostics

The helper writes `mutation-preflight.json` and bounded per-check logs under
`checks/`. Both workflows upload the directory under `always()`:
`mutation-preflight-diagnostics-mutmut` for the mutmut lane, and
`mutation-preflight-diagnostics-<slug>-<shard>` for each cargo shard. The job
summary carries the same phases as a table. Each phase emits one
`mutation_preflight_phase` line on standard output, and every finding becomes
one `mutation_preflight_finding` line on standard error naming the phase it
came from. A failing run exits non-zero, so the mutation run never starts.

## 6. Fix the findings

Fix what each finding names: add the missing `also_copy` entry, install the
command, select an interpreter inside `requires-python`, pin the revision the
lock records, or repair the declared check. Re-run the helper locally until
every phase reports `pass`, `skipped` or `unknown`.

`pass` means the phase established what it checks. `skipped` means it does not
apply to this lane, or nothing was declared for it; on the mutmut lane `checks`
also reports `skipped` when the interpreter phase failed, and the reason is
recorded. `unknown` means the helper could not decide, and on its own does not
fail the run: supply the missing input when the check matters, such as
`project-python` on the cargo lane or a `supported_python` declaration for a
native dependency. An unknown mutmut release is reported the same way rather
than assumed to copy what a known release copies.

## 7. Keep it blocking

The input is blocking by design: any `fail` exits non-zero. Once the findings
are fixed, leave `preflight: true` on the default branch, so a requirement that
regresses stops the run before a mutant is enumerated. Setting the input back to
`false` restores the previous behaviour but gives up that guarantee.

## 8. `install-nixie`: the default Merman release and the glibc floor

Read this section if a workflow uses
`leynos/shared-actions/.github/actions/install-nixie` and leaves
`merman-version` unset, or runs it on a Linux runner older than Ubuntu 24.04. A
caller that sets `merman-version` explicitly sees no change.

### 8.1 The default moves to Merman 0.8.0

Before, a caller that does not pass `merman-version` installs `0.7.0`. After,
it installs `0.8.0`, the first stable release that publishes binaries for every
supported target. The Merman command-line interface differs between the two:
`0.8.0` refuses a markdown export unless the artefacts directory lies below the
parent of the rewritten output document, not of the input. An output in
`build/` with artefacts in `docs/` fails even when the input is in `docs/`. A
Makefile that exports Mermaid diagrams should call `merman-cli batch` with an
output directory per file.

To keep the old behaviour, pin it:

<!-- tested-example: install-nixie-pin-merman-0-7-0 -->
```yaml
- uses: leynos/shared-actions/.github/actions/install-nixie@<pinned-sha>
  with:
    merman-version: "0.7.0"
```

### 8.2 The glibc floor of the Linux binaries

The Linux Merman binaries link against the glibc of the machine that built them:

| Release               | glibc floor | Runner that satisfies it |
| --------------------- | ----------- | ------------------------ |
| 0.7.0, 0.10.0, 0.11.0 | 2.35        | Ubuntu 22.04 or newer    |
| 0.8.0, 0.9.4, 0.12.2  | 2.38        | Ubuntu 24.04 or newer    |

_Table 2: glibc floors read from the published `x86_64` Linux archives; 0.8.0
was checked for `aarch64` as well._

The floor follows no version order, so the action does not gate on it. When the
installed binary fails its version probe on Linux, the error names the runner's
glibc and adds advice when that glibc is below 2.38. If `getconf` fails or
returns no value, the error adds neither the version nor the advice. On an
Ubuntu 22.04 runner, move the job to Ubuntu 24.04 or pin a release that needs
glibc 2.35.

### 8.3 Linux/ARM64 runners

`0.7.0` publishes only an `x86_64` Linux archive. An ARM64 job that pinned
`0.7.0` to avoid the glibc floor would fail to find a binary, and the action
never compiles from source. Use an Ubuntu 24.04 ARM64 runner with the default.

## 9. Check out build-graph submodules

A caller whose build graph includes a git submodule, such as a Cargo path
dependency under `third_party/`, passes `submodules: recursive` to
`mutation-cargo.yml`. `recursive` is required when that dependency contains
nested submodules; `'true'` checks out top-level submodules only. The default
`'false'` keeps the current checkout, and the input is a no-op for a repository
without a `.gitmodules`. The caller job's checkout does not populate the
reusable workflow's jobs, and the workflow has no separate credential input for
its `detect` checkout; the submodule must be public or accessible with the
caller's `github.token`. A private secondary repository should use a workflow
that can authenticate inside its mutation job.

Before the change, the caller pins its current revision and sets no submodule
input:

<!-- tested-example: submodules-caller-before -->
```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-cargo.yml@<pinned-sha>
```

After, the caller pins a reviewed revision that contains the input and opts in:

<!-- tested-example: submodules-caller-after -->
```yaml
jobs:
  mutation:
    uses: leynos/shared-actions/.github/workflows/mutation-cargo.yml@<reviewed-sha>
    with:
      submodules: recursive
```

## 10. Install prerequisites the mutmut job owns

`mutation-mutmut.yml` gains two optional boolean inputs, both defaulting to
`false`. They let the workflow's own `mutants` job install a prerequisite that
a caller job cannot supply: the workflow owns that job, so another job cannot
put a binary on its `PATH` or prepare its Python environment. A caller that
sets neither input keeps the existing job, including its plain
`uv run --with mutmut==<pin>` contract.

- `install-makeutil: true` runs the pinned `install-makeutil` composite action
  after change detection and before the preflight, so the Makefile parser is on
  the job's `PATH`. Set it when the baseline suite parses its Makefile;
  preflight still only checks prerequisites and never installs them.
- `prepare-environment: true` builds one library directory under
  `$RUNNER_TEMP/mutation-libraries`, outside the checkout, from the caller's
  lock (`uv sync --no-install-project`, with `--locked` only when a `uv.lock`
  exists), installs the pinned mutmut into it, and appends its `site-packages`
  to `PYTHONPATH` for later steps. Set it when the baseline spawns its own `uv`
  or `python`, which otherwise resolves an environment without mutmut.

Pass either input in the caller's `with:` block alongside the existing
`mutation-mutmut.yml` inputs. A caller that opts into neither is unchanged. See
[Installing a caller prerequisite the job owns](mutation-mutmut-workflow.md#installing-a-caller-prerequisite-the-job-owns)
for the full behaviour.

## What does not need to change

A caller that leaves `preflight` at its default keeps the same job. The
baseline, mutant selection, result parsing and reporting are unchanged: the
preflight validates prerequisites and is not a replacement baseline. The two new
`mutation-mutmut.yml` inputs, `install-makeutil` and `prepare-environment`,
also default to `false`, so a caller that sets neither runs the job it ran
before.

The optional cache backend is also unchanged. A backend that is down keeps
using the existing `setup-rust` uncached fallback and publishes its status, so
a backend outage cannot turn a real baseline failure into a preflight failure,
or the reverse. Backend ownership, wrapper scope, runner placement and cache
limits are unchanged.

The declaration can stay in place even if the input is later disabled: it is
read only when the input is enabled, and nothing outside the job's workspace or
runner temporary directory is written.

## Migration checklist

- [ ] Decide which mutation callers adopt the preflight.
- [ ] Write one declaration, in `[tool.mutation-preflight]` or
      `.github/mutation-preflight.toml`, and not both.
- [ ] Name the commands, paths, native package and checks the run depends on.
- [ ] Supply `project-python` on the cargo lane where a native range is
      declared.
- [ ] Run the helper locally until every phase reports `pass`, `skipped` or
      `unknown`.
- [ ] Set `preflight: true` and confirm the diagnostics artefact is uploaded.
- [ ] Leave the input enabled on the default branch so a regression blocks.
- [ ] If the build graph includes a git submodule, set
      `submodules: recursive` on the mutation caller.
- [ ] If the mutmut baseline parses its Makefile or spawns its own `uv` or
      `python`, set `install-makeutil: true` or `prepare-environment: true`.

- [ ] List the workflows that call `install-nixie` without `merman-version`, and
      confirm each runs on Ubuntu 24.04 or pin a glibc 2.35 release.

## Common errors and fixes

- **Error:** `required command 'mdtablefix' is not on PATH; install it before
  the mutation run, or stop declaring it`
  - **Fix:** install the command in the job, or remove the declaration entry.

- **Error:** `required command 'mold' does not report '2.40.4': it printed
  'mold 2.41.0'`
  - **Fix:** pin the version the installed tool actually reports, or install the
    release the declaration names.

<!-- markdownlint-disable MD013 -->

- **Error:** `sandbox path 'fixtures/data.json' is not materialized in mutants/: add it to [tool.mutmut] also_copy, because the selected mutmut copies only
  ['src'] and root ['*.json']`
  - **Fix:** add the path to `[tool.mutmut] also_copy`, or point the declaration
    at a path mutmut already copies. The two lists are the selected release's
    copy contract, so they name what the preflight read from `[tool.mutmut]`.

<!-- markdownlint-enable MD013 -->

- **Error:** `sandbox path 'linked.md' is not in the checkout, so the declaration
  names a requirement nothing satisfies`
  - **Fix:** a dangling symlink counts as missing because nothing is there to
    copy; supply the link's target or declare the real path.

- **Error:** `pyproject.toml: [tool.mutmut] is not a table, so what mutmut
  copies cannot be established`
  - **Fix:** write `[tool.mutmut]` as a table. mutmut selects a present value,
    and fails on it, so the preflight refuses the value rather than falling back
    to `setup.cfg`.

- **Error:** `the declared native dependency 'tei-rapporteur' is not in uv.lock`
  - **Fix:** run `uv lock` so the dependency is recorded, and check the declared
    name against the lock entry.

- **Error:** `uv.lock pins tei-rapporteur at revision 'abc123', which is not the
  declared revision 'def456'`
  - **Fix:** declare the revision the lock records, or relock at the revision
    the declaration names.

- **Error:** `the native probe for tei-rapporteur failed with exit code 1: <first
  diagnostic>`
  - **Fix:** repair the build or import the probe exercises, under the project
    interpreter the run selected.

<!-- markdownlint-disable MD013 -->

- **Error:**
  `the native probe for tei-rapporteur changed uv.lock from version '0.3.1', source 'git=https://example.invalid/tei.git?rev=abc123', revision 'abc123' to version '0.3.1', source 'git=https://example.invalid/tei.git?rev=def456', revision 'def456'; run the probe with the lock enforced (uv's --locked or UV_LOCKED) so it cannot relock the project`
  - **Fix:** run the probe so it cannot rewrite the lock, for example
    `uv run --locked`, or relock the project first, so the identity the probe
    works from is the one the declaration names.

- **Error:**
  `a declared check changed uv.lock for tei-rapporteur from version '0.3.1', source 'git=https://example.invalid/tei.git?rev=abc123', revision 'abc123' to version '0.3.1', source 'git=https://example.invalid/tei.git?rev=def456', revision 'def456'; run the checks with the lock enforced (uv's --locked or UV_LOCKED) so they cannot relock the project`
  - **Fix:** run the check in locked mode, for example `uv run --locked`, so the
    judgement after the checks describes the lock the mutation run will use.
    The native phase reads the lock before the checks and again after them, and
    fails when the identity moved.

<!-- markdownlint-enable MD013 -->

- **Error:** `check 'collect' failed with exit code 2 from '.': <last line>`
  - **Fix:** repair the declared check, or correct its `cwd`, `env` or test
    selection so it runs the way the mutation run does.

- **Error:** `the repository '/path/to/project' is not a directory`
  - **Fix:** point `INPUT_REPOSITORY`, or the workflow's checkout, at the
    repository root.
