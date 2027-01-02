# Mutation testing reusable workflow (cargo-mutants)

Runs scheduled, informational mutation testing for Rust repositories with
[`cargo-mutants`](https://mutants.rs/). A change-detection guard makes quiet
days a cheap no-op; scoped runs mutate only recently changed files; manual
dispatch runs mutate everything, fanned out across shards. Surviving mutants
are reported in the job summary and as artefacts. The workflow never gates pull
requests.

## Behaviour

- **Scheduled runs** scan commits reachable from `base-ref` within
  `window-hours` (commit timestamps, so fresh CI clones work), bucket changed
  `*.rs` files into targets, and mutate only those files. When nothing relevant
  changed, the run writes a skip message to the job summary and finishes in
  seconds.
- **`workflow_dispatch` runs** bypass the guard and run a full,
  unscoped mutation of every target, fanning the root target out across
  `shard-count` matrix legs (`cargo mutants --shard k/N`). Size the shard count
  so each leg fits the `timeout-minutes` ceiling; as a data point, a crate
  producing ~1,800 mutants needs roughly 15 single-job hours, and 6 shards
  bring that to ~2.5–3 hours per leg.
- **Exit codes** follow the informational contract: cargo-mutants exit
  codes 2 (missed mutants) and 3 (timeouts) are treated as success — survivors
  are the deliverable — while 1 (usage error), 4 (baseline tests already
  failing), and 70 (internal error) fail the job.
- **Reports:** each matrix leg uploads its `mutants.out/` directory as
  a `mutation-report-<target>-<shard>` artefact; a final job merges all legs
  and posts per-target outcome counts plus a surviving-mutants table to the job
  summary.

## Required permissions

The caller job must grant:

```yaml
permissions:
  contents: read
  id-token: write # resolves the pinned workflow source via OIDC
```

The `Install cargo-mutants` step passes the workflow token (`github.token`) to
`cargo binstall` as `GITHUB_TOKEN`, which needs no scope beyond the
`contents: read` above. Without a token, binstall's release lookups on
`api.github.com` are rate limited by runner IP; a 403 makes it wait 120 seconds
and then compile the crate from source. A warm cache hides that, so
`workflow_scripts/tests/test_mutation_cargo_binstall_token.py` asserts the
token on every `cargo binstall` step of the workflow. The same gap exists in
callers' own steps and is tracked separately.

## Usage

```yaml
name: Mutation testing

on:
  schedule:
    - cron: "30 4 * * *" # daily; guard makes quiet days a no-op
  workflow_dispatch:

# Serialize runs; informational runs queue rather than cancel.
concurrency:
  group: mutation-testing-${{ github.ref }}
  cancel-in-progress: false

jobs:
  mutation:
    permissions:
      contents: read
      id-token: write
    uses: leynos/shared-actions/.github/workflows/mutation-cargo.yml@<pinned-sha>
    with:
      # Workspace crates outside the root need separate invocations.
      extra-crate-dirs: "my_testkit"
      # Keep example/test scaffolding out of the survivors table.
      exclude-globs: "src/examples.rs,src/test_helpers.rs"
      # Run feature-gated tests against mutants too.
      extra-args: "--all-features"
```

## Inputs

| Input                   | Default                   | Purpose                                                                                                                                                                                                                 |
| ----------------------- | ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `paths`                 | `src/,examples/,benches/` | Path prefixes belonging to the root target.                                                                                                                                                                             |
| `extra-crate-dirs`      | (empty)                   | Non-workspace crate directories mutated as separate targets.                                                                                                                                                            |
| `exclude-globs`         | (empty)                   | Comma-separated `--exclude` globs.                                                                                                                                                                                      |
| `window-hours`          | `25`                      | Detection window; keep one hour wider than the cadence.                                                                                                                                                                 |
| `base-ref`              | `origin/main`             | Reference scanned for changes.                                                                                                                                                                                          |
| `timeout-multiplier`    | `3`                       | Per-mutant timeout as a multiple of the baseline.                                                                                                                                                                       |
| `timeout-minutes`       | `300`                     | Per-job ceiling.                                                                                                                                                                                                        |
| `shard-count`           | `6`                       | Fan-out for full dispatch runs (scoped runs stay single-shard).                                                                                                                                                         |
| `full-run`              | `false`                   | Scheduled runs mutate everything, as a manual run does, sharded by `shard-count`.                                                                                                                                       |
| `cargo-mutants-version` | pinned                    | Tool version; the summary parser is validated against it.                                                                                                                                                               |
| `extra-args`            | (empty)                   | Extra cargo-mutants arguments (shell-lexed), e.g. `--all-features`.                                                                                                                                                     |
| `runner`                | `ubuntu-latest`           | Runner label for the mutants job.                                                                                                                                                                                       |
| `rustflags`             | (empty)                   | Nonempty literal Cargo-child `RUSTFLAGS` replacement; removes inherited `CARGO_ENCODED_RUSTFLAGS`. Empty preserves both.                                                                                                |
| `cap-lints`             | `true`                    | Cap lints at warnings for mutant builds, so a denied warning does not leave a mutant untested. Set `false` when the suite's own tests expect a denied lint.                                                             |
| `allow-no-mutants`      | `false`                   | Accept a run that enumerated no mutants; left false, an empty run fails.                                                                                                                                                |
| `setup-commands`        | (empty)                   | Shell commands run before cargo-mutants in each mutants job (e.g. `sudo apt-get install -y mold` when the repo's `.cargo/config.toml` selects that linker).                                                             |
| `install-mold`          | `false`                   | `"true"` installs the pinned mold linker through `setup-rust` on Linux runners, for repos whose `.cargo/config.toml` selects it. Sets no linker flag.                                                                   |
| `install-mdtablefix`    | `false`                   | `"true"` installs the pinned mdtablefix binary before caller setup commands, using the shared trusted installer.                                                                                                        |
| `mdtablefix-version`    | `0.6.1`                   | Exact mdtablefix release to install when `install-mdtablefix` is `"true"`.                                                                                                                                              |
| `mdtablefix-sha256`     | (empty)                   | Optional SHA-256 digest for the installed mdtablefix executable.                                                                                                                                                        |
| `install-clang-lld`     | `false`                   | `"true"` installs clang and lld through `setup-rust` on Linux runners; elsewhere it skips with a notice. Sets no linker flag.                                                                                           |
| `preflight`             | `false`                   | Validate the declared mutation environment before any mutant is enumerated; see [Mutation environment preflight](mutation-preflight.md).                                                                                |
| `project-python`        | (empty)                   | The interpreter the mutated crate's Python bindings are built and tested against; judges a declared `native.supported_python` range. Empty reports native support as unknown.                                           |
| `submodules`            | `'false'`                 | How to check out the caller's git submodules, forwarded to `actions/checkout` (`'false'`, `'true'` for top-level only, or `recursive` for nested). Set for callers that vendor a build-graph dependency as a submodule. |

## Replacing Rustflags for mutation testing

Set `rustflags: '-D warnings'` to replace `RUSTFLAGS` only in the Cargo-mutants
child and remove that child's inherited `CARGO_ENCODED_RUSTFLAGS`. Include any
production flags needed in the replacement. Omitted or empty input preserves
both inherited variables exactly; an explicit empty replacement is not
supported.

The value is passed literally, without shell evaluation or whitespace trimming.
Carriage returns, newlines and NUL are rejected. This late child override does
not change `setup-rust`, the selected compiler or any mutation warning default.

The workflow keeps its external file, exclude-glob and extra-argument inputs as
strings. Its Python API accepts tuples of strings for those fields. The adapter
splits file paths on whitespace, trims comma-separated exclude globs and drops
empty entries, and parses extra arguments with `shlex.split`. The
`INPUT_ALLOW_NO_MUTANTS` environment value remains a string. Only a trimmed,
case-insensitive `true` is passed to the Python API as `True`.

## Installing mold

Pass `install-mold: 'true'` when the caller's `.cargo/config.toml` selects the
mold linker, so the scheduled run finds it. The input is forwarded to the
`setup-rust` step, which verifies the pinned release against its recorded
SHA-256 and puts `mold` and `ld.mold` on `PATH`; see the `setup-rust` section
of the users' guide. Prefer it to an `apt-get` line in `setup-commands`.

The workflow does not change `setup-rust`'s `rustflags` default. That default
exports `RUSTFLAGS="-D warnings"`, and Cargo takes `RUSTFLAGS` over every
`rustflags` entry in `.cargo/config.toml`, so a mold flag set there does not
apply in these runs; mold is installed, and used only where the configuration
selects it through `linker`.

## Installing clang and lld

Pass `install-clang-lld: 'true'` when the caller's `.cargo/config.toml` selects
clang as the linker driver or lld. The input is forwarded to the `setup-rust`
step, which installs both packages on Linux and fails unless `clang` and
`ld.lld` resolve on `PATH`. Prefer it to an `apt-get` line in `setup-commands`.
Like `install-mold`, it sets no linker flag.

## Installing mdtablefix

Pass `install-mdtablefix: 'true'` when the mutation baseline launches
`mdtablefix` as a subprocess. The workflow calls the repository's shared
`install-mdtablefix` composite action by full commit SHA, with the requested
version and optional caller-pinned SHA-256 digest, after `Setup Rust` and
before caller `setup-commands`. An empty digest uses the release's published
checksum; a supplied digest replaces that checksum. The pinned action works
whether the reusable workflow source needs a separate checkout or is already
available in a local `act` workspace. It installs a trusted prebuilt release
binary; it does not compile mdtablefix from source.

## Validating the environment first

Set `preflight: true` once the repository declares what its mutation run needs
in `[tool.mutation-preflight]` (or `.github/mutation-preflight.toml`). The
preflight runs in each mutants shard, after the toolchain is installed and
before `cargo mutants`, so a missing linker or helper binary, a version that is
not the one declared, or a failing declared check stops the shard before it
enumerates a single mutant. It runs per shard rather than as its own job on
purpose: the declared commands are installed by steps in that job, so a
separate job would inspect a different environment from the one the mutants run
in.

`sandbox_paths` is refused on this lane, because cargo-mutants copies the whole
working tree; declare `require_commands`, `native` and `checks` instead. The
shard uploads `mutation-preflight-diagnostics-<target>-<shard>` under
`always()`. The full declaration schema and phase contract are in
[Mutation environment preflight](mutation-preflight.md).

A crate with Python bindings should also set `project-python` to the
interpreter its bindings are built and tested against. Without it the native
phase reports a declared support range as `unknown`, which is surfaced but does
not block, so an unsupported tuple would not stop the shard. The value is the
project's interpreter, not the 3.13 the shards use for the workflow's own
scripts.

## Suites that expect a denied lint

Set `cap-lints: false` where the tests compile code and expect a denied lint, as
`trybuild` and other UI tests do: with lints capped at warnings, the unmutated
baseline fails. A `cap_lints = true` in the repository's `.cargo/mutants.toml`
still applies then; pass `extra-args: "--cap-lints=false"` to override it.

## Choosing the runner

`runner` names the runner label for the mutants job; the detect and summarize
jobs stay on `ubuntu-latest`. One case needs it: `ubuntu-latest` is Ubuntu
26.04, where PostgreSQL 17.11.0 and 18.6.0 cannot load `libxml2.so.2` and no
package provides it, so a suite that runs either passes `runner: ubuntu-24.04`.
An Ubicloud label also needs the repository's Ubicloud runner switch.

## Empty change-scoped runs

A scheduled run that finds no mutant in the changed files lists the whole tree
under the same filters. If each changed file's package has a mutant somewhere,
the files held nothing to mutate and the run passes with a notice. If a package
is never reached, as for a member of a root-package workspace mutated without
`--workspace`, the run fails and names the files. Excluded files are left out
of the judgement.

Each mutants job logs memory and disk headroom every five minutes, so a runner
that is lost still leaves the figures in the log.

## Notes

- A day whose only Rust changes are test files skips the job. Change
  detection drops the files cargo-mutants never mutates, integration tests,
  `src/tests/` modules and `*_test.rs` or `*_tests.rs` companions, before
  scoping. If no mutable source is left, the run reports `nothing to mutate`
  and stays green rather than building a baseline to enumerate zero. The rule
  is narrow on purpose: it names only the conventions cargo-mutants itself
  skips, because a rule that guessed would drop sources a caller expected to be
  covered. `src/testing/` is production support code and stays.
- A run that finds no mutants fails. cargo-mutants exits `0` both when
  every mutant was caught and when its filters matched nothing, so an empty run
  used to be recorded as `all mutants caught`. Four consumers were passing that
  way, one of them for weeks, which is why the default is closed rather than
  staged. Set `allow-no-mutants: true` where an empty run is genuinely
  expected; the outcome still reports that nothing was found, so the lane
  cannot be mistaken for a working one.
- The check reads the mutant inventory cargo-mutants writes to
  `mutants.out/mutants.json`. A missing or unreadable inventory is treated as
  unknown rather than empty, so a tool version that stops writing it does not
  fail every caller at once. Sharded runs are exempt: sharding splits the
  inventory after enumeration, so a project with fewer mutants than shards
  leaves some shards legitimately empty. An `--output` directory passed through
  `extra-args` is honoured when locating the inventory, since reading the
  default location regardless would find nothing and hand the empty run back
  its clean pass.
- An unreadable inventory is announced, not merely tolerated. The
  step emits a warning naming the path and a `mutation_cargo_inventory` metric,
  so a cargo-mutants change that stops writing the file appears in the series
  instead of quietly restoring the vacuous pass everywhere at once.
- A run in which *every* shard is empty still fails. The
  per-shard exemption would otherwise leave exactly the vacuity being fixed, so
  the summary job, which is the only place holding all the shards at once, sums
  their inventories and fails when the total is zero. `allow-no-mutants`
  governs that verdict too.
- Set `submodules: recursive` when the caller vendors a build-graph dependency
  as a git submodule — for example a Cargo path dependency under `third_party/`.
  `recursive` is required when that dependency contains nested submodules;
  `'true'` checks out top-level submodules only. The default checkout leaves
  the submodule directory empty, so the unmutated baseline fails to build
  (`failed to read .../Cargo.toml`) before any mutant runs. The input is a
  no-op for callers without a `.gitmodules`. The caller job's own checkout does
  not populate the reusable workflow's jobs, and the workflow has no separate
  credential input for its `detect` checkout; submodules must be public or
  accessible with the caller repository's `github.token`. A private secondary
  repository should use a workflow that can authenticate inside its mutation
  job.

- The `cargo-mutants-version` default is pinned because the
  `outcomes.json` format is documented as unstable and the summary parser must
  match it. Override only alongside a parser check.
- A crate listed in `extra-crate-dirs` may be on its own or belong to a nested
  workspace that the root workspace excludes. List each crate of a nested
  workspace, not the workspace's directory. The result of leaving one out
  depends on `paths`. If `paths` covers the crate, a scheduled run hands its
  files to the root workspace, which cannot see them, and fails because it
  found no mutants. If `paths` does not cover it, its changes are skipped
  without a failure.
- `exclude-globs` applies to every target. Write a glob relative to the
  repository root to exclude files from the root target, and relative to the
  crate to exclude files from a crate in `extra-crate-dirs`. The second form
  works for a crate in a nested workspace too.
- Crates whose test coverage lives in a sibling crate (testkit and
  companion crates listed in `extra-crate-dirs`) report mostly false survivors,
  because only the crate's own tests run against its mutants. Treat those
  tables as advisory.
- Some survivors are equivalent mutants (behaviour-preserving
  rewrites); triage before turning the table into test tasks.
- GitHub disables cron triggers after 60 days of repository
  inactivity; a quiet repository silently stops running, which is an acceptable
  failure mode for an informational workflow.

## Local validation

Guard-path integration tests run under [`act`] via the shared harness:

```sh
ACT_WORKFLOW_TESTS=1 make test
```

See `tests/workflows/test_mutation_workflows.py` and
`docs/local-validation-of-github-actions-with-act-and-pytest.md`. The
mutation-run path itself is covered by the `workflow_scripts` unit tests; act
cannot inject stub toolchains into a `workflow_call` job.

[`act`]: https://github.com/nektos/act
