# Migrating to `extra-cargo-args` in `generate-coverage`

This guide covers the optional `extra-cargo-args` input added to the
`generate-coverage` action. It lets a caller append Cargo selection flags to
the Rust coverage run so that a workspace whose CI-tested crate set differs from
`--workspace` can still use the action and its ratchet. Adopting it is
optional: an absent or empty value keeps the existing
`cargo llvm-cov --workspace` command.

## Who should read this

Read this if the repository's test suite does not run as a bare
`cargo llvm-cov --workspace` build: for example, when `make test` excludes
`rustc_*` proxy shims, path-dependency fixtures or dylint UI-test crates. Those
repositories currently keep coverage outside the action and lose the ratchet;
this input lets them measure the same crate set their tests build.

## Impact at a glance

| Priority         | Area               | What to do                                                                                                                     |
| ---------------- | ------------------ | ------------------------------------------------------------------------------------------------------------------------------ |
| Optional         | Workspace scope    | Set `extra-cargo-args` to the package selectors or exclusions the test suite uses.                                             |
| Optional         | Auxiliary runs     | Leave the defaults; package selection and feature flags are forwarded to `build-only` and doctests automatically.              |
| Required if used | `coverage-command` | Do not combine the two inputs; the action refuses `extra-cargo-args` when a caller-supplied command replaces `cargo llvm-cov`. |

_Table 1: Obligations when adopting `extra-cargo-args` in `generate-coverage`._

## 1. Append the selection to the coverage step

Set `extra-cargo-args` on the `generate-coverage` step. The value is split once
with Python's `shlex.split` rules, so quotes group text into one Cargo argument
and no shell is invoked. Exclusion-heavy workspaces keep `--workspace` and
refine it:

<!-- tested-example: exclude-crates -->

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    extra-cargo-args: >-
      --exclude rustc-proxy
      --exclude lint-fixture
```

A package selector replaces the default `--workspace`, so the run measures only
that package:

<!-- tested-example: single-crate -->

```yaml
- uses: leynos/shared-actions/.github/actions/generate-coverage@eb124ecd079a40f01e7062301a21d68579a3ce13
  with:
    output-path: coverage.xml
    extra-cargo-args: --package coverage-helper
```

Package selectors are `-p`, `-p<crate>`, `--package` and `--package=<crate>`.
An exclusion such as `--exclude <crate>` does not restore `--workspace` when a
package selector has already suppressed it.

## 2. Keep the auxiliary runs aligned

When `build-only` is enabled, the warm-up compiles with the underlying runner
(`cargo nextest run --no-run` or `cargo test --no-run`) rather than
`cargo llvm-cov`. Package selection and feature flags from `extra-cargo-args`
are forwarded to that build, `--exclude-from-test` becomes Cargo's `--exclude`,
and a package selector replaces its default `--workspace`. An explicit
`--workspace` or its `--all` alias is preserved without duplication.

The same applies to the separate doctest run when `doctests` is enabled:
package selection and feature flags are forwarded, while other options,
including report-only ones, stay with `cargo llvm-cov`. This keeps the warm-up
and doctests compiling the same crate set and features as the coverage run.

## 3. Keep `coverage-command` out of the step

`extra-cargo-args` is a Cargo-driven input. When `coverage-command` replaces
the action's own `cargo llvm-cov` run, the extra arguments would be ignored, so
the action refuses the combination before anything runs. Remove
`extra-cargo-args` and let the command choose its own crates, passes and flags.

## What does not need to change

A caller that leaves `extra-cargo-args` empty produces the same command as
before: `cargo llvm-cov --workspace` plus its existing feature and target
selection. The input is additive within `v1`; no existing input, output,
ratchet baseline or artefact changes. The composite action passes the value
through the environment, so a workflow that does not declare the input is
unaffected.

## Migration checklist

- [ ] Identify the package selectors or exclusions the repository's test suite
      uses.
- [ ] Set `extra-cargo-args` on the `generate-coverage` step with that
      selection.
- [ ] Confirm the step does not also set `coverage-command`.
- [ ] If `build-only` or `doctests` is enabled, confirm the warm-up and doctest
      runs still pass with the forwarded selection.
- [ ] Compare the reported percentage with the previous out-of-action coverage
      figure before enabling `with-ratchet`.

## Common errors and fixes

- **Error:** `::error::Invalid extra-cargo-args value: No closing quotation`
  - **Fix:** Balance the quotes in the value. Quotes group one Cargo argument;
    an unmatched quote is rejected before Cargo starts.
- **Error:** `::error::Invalid extra-cargo-args value: bare '--' is reserved by
  the action`
  - **Fix:** Remove the standalone `--`. The action owns the argument boundary
    and its report flags; use `cucumber-rs-args` for cucumber test-runner
    arguments.
- **Error:** `::error::coverage-command replaces the cargo llvm-cov run, so
  extra-cargo-args would be ignored; remove it and let the command choose`
  - **Fix:** Remove `extra-cargo-args` from a step that sets
    `coverage-command`.

## Where to look next

- The [action README](../.github/actions/generate-coverage/README.md) carries
  the full input and output tables.
- The [user's guide](users-guide.md#rust-workspace-arguments) keeps the
  behavioural reference for the Rust workspace arguments.
- The [coverage generation design](generate-coverage-design.md) records why the
  input exists and how the command is composed.
