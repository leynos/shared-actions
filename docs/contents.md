# Documentation contents

- [Documentation contents](contents.md): find guides, designs, and plans.

## Use actions and helpers

- [User's guide](users-guide.md): configure Rust caching, compiler flags,
  coverage reporting, Nixie installation, and the vendored uv helper.
- [Windows GNU LLVM builds](windows-gnullvm-build.md): build Windows packages
  with LLVM's MinGW toolchain.
- [CmdMox user's guide](cmd-mox-users-guide.md): mock and inspect external
  commands in Python tests.
- [CmdMox migration guide](cmd-mox-v0-3-0-migration-guide.md) and
  [adoption evidence](postmortems/cmd-mox-v0-3-0-beta1-adoption.md).
- [Python import-path helpers](syspath-hack-users-guide.md): configure module
  search paths and discover repository roots.

## Configure reusable workflows

- [Dependabot auto-merge](dependabot-automerge-workflow.md): configure
  eligibility checks and automatic merging.
- [Delayed pull request comments](delayed-pr-comment-workflow.md): schedule a
  bounded delay before posting a requested comment.
- [Rust mutation testing](mutation-cargo-workflow.md): run scoped or scheduled
  `cargo-mutants` checks and inspect their results.
- [Python mutation testing](mutation-mutmut-workflow.md): configure `mutmut`
  runs and collect their results.
- [Mutation environment preflight](mutation-preflight.md): check prerequisites
  and interpret failures before a mutation run starts.

## Adopt action and workflow changes

- [Mutation Cargo Rustflags](migrating-to-mutation-cargo-rustflags.md):
  adopt the optional child-only flag replacement and update direct Python
  callers to typed arguments.
- [Mutation preflight migration](v1-3-0-migration-guide.md): move from v1.2.2 to
  v1.3.0, opt into environment checks, and meet the `install-nixie` glibc floor.
- [Audited Dependabot auto-merge](migrating-to-audited-dependabot-automerge.md):
  adapt callers to commit-author eligibility checks.
- [Job telemetry](migrating-to-ci-telemetry.md): add resource sampling and
  structured job outcomes.
- [sccache reporting](migrating-to-sccache-report.md): report cache statistics
  when the cache server starts or falls back.
- [clang and lld setup](migrating-to-setup-rust-clang-lld.md): adopt the
  optional Linux compiler and linker installation inputs.
- [Compiler-wrapper scope](migrating-to-the-export-rustc-wrapper-input.md):
  decline the job-wide sccache wrapper where a step requires another scope.
- [Linux validation image refresh](migrating-to-validate-linux-packages-image-refresh.md):
  adopt registry refreshes for package-validation images.
- [Linux package additional files](migrating-to-linux-packages-additional-files.md):
  install shell completions and other payload with `linux-packages`.
- [Coverage Cargo arguments](migrating-to-generate-coverage-extra-cargo-args.md):
  scope Rust coverage to the crate set a workspace's CI tests.
- [Verified prebuilt tools](migrating-to-verified-prebuilt-tools.md): migrate
  tool installers to releases with pinned digests.
- [Coverage upload scope](migrating-cv005-contracts-lane-upload-scope.md): adopt
  the scoped upload rule in `cv005-contracts` 0.2.0.

## Review proposed Python release preparation

These documents describe planned infrastructure. The proposed actions await
implementation.

- [Python release preparation design](python-release-preparation-design.md):
  review identities, distribution handling, trust boundaries, and recovery.
- [Python release adoption guide](python-release-adoption-guide.md): plan
  staged adoption with repository-specific build and publication contracts.
- [Roadmap](roadmap.md): track implementation, rehearsal, and adoption tasks.

## Review proposed crates.io trusted publishing

These documents describe planned infrastructure. The proposed actions await
implementation.

- [Crates.io trusted publishing design](crates-io-trusted-publishing-design.md):
  review candidate receipts, publishing boundaries, and finalization.
- [Roadmap](crates-io-trusted-publishing-roadmap.md): track implementation,
  qualification, and adopter migration.

## Read design references

- [Coverage generation design](generate-coverage-design.md): understand the
  coverage action's architecture and recorded changes.
- [Rust build and release design](rust-build-release-pipeline.md): review the
  proposed declarative build and packaging architecture.
- [Python command-mocking design](python-native-command-mocking-design.md):
  understand command interception, transport, and lifecycle contracts.
- [Composite actions and workflows](composite-actions-vs-full-workflows.md):
  compare orchestration boundaries before choosing a reusable component.

## Maintain the repository

- [Developer's guide](developers-guide.md): maintain action internals,
  implementation contracts, and tooling.
- [Scripting standards](scripting-standards.md): write and maintain repository
  scripts.
- [Python action scripts](python-action-scripts.md): structure helpers and
  declare their runtime dependencies.
- [Local workflow validation](local-validation-of-github-actions-with-act-and-pytest.md):
  test workflow behaviour with `act` and `pytest`.
- [Documentation style guide](documentation-style-guide.md): apply spelling,
  formatting, and document conventions.

## Find decisions and investigation records

- [Architecture decision records](adrs/): find accepted decisions, constraints,
  and their rationale.
- [Execution plans](execplans/): follow implementation plans and their recorded
  progress.
- [Debugging records](debugging/): consult focused investigations and their
  evidence.
