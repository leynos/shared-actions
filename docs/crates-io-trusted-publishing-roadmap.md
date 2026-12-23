# Crates.io trusted publishing roadmap

This proposed roadmap covers the candidates and crates.io trusted publishing
programme defined by the
[design document](crates-io-trusted-publishing-design.md). It complements the
existing [architectural decisions](adrs/) and does not describe the entire
shared-actions backlog. Phases carry testable ideas, steps answer delivery
questions, and tasks define observable execution units. The roadmap makes no
calendar commitments.

The evidence baseline is 2026-12-02. Lading merged the referenced
[Lading Phase 6 proposal](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#6-retained-release-candidates-and-trusted-publishing)
in [Lading PR #439](https://github.com/leynos/lading/pull/439), but its design
remains proposed and its tasks remain unchecked. Every task below starts
unchecked. Local dotted numbers refer to this roadmap; numbers prefixed with
`Lading` refer to that pinned upstream proposal. Existing actions do not
satisfy these proposed contracts merely because they provide similar
installation or upload helpers.

Behavioural prerequisites identify the Lading capabilities needed to exercise
each shared component. Draft contracts and fixtures can support parallel
implementation, but task 2.4.4 separately requires the released distribution
and caller fixtures from Lading 6.5.2 and 6.6.1 before production adoption.
Lading 6.6.2, 6.6.3, and 6.6.4 mirror completed shared-actions, Wireframe, and
Netsuke work; they never become prerequisites for that same work. Alternative
registries, automatic first-crate bootstrap, cross-repository transactions,
detached cross-run admission, signing and attestations, and generalized binary
packaging remain outside this programme. See
[design §§8–10](crates-io-trusted-publishing-design.md#8-dependencies-and-actionable-gaps).

## 1. Rehearse portable release candidates without publishing privileges

Idea: if a repository can prepare, retain, admit, and survey one immutable
candidate without publishing authority, the same contract can support both
library and application releases without duplicating repository-specific
packaging policy in GitHub orchestration.

This phase delivers the rehearsal path and the evidence that later privileged
jobs consume. It tests the producer and rerun boundaries before introducing
OpenID Connect (OIDC), registry credentials, or GitHub release writes. Lading
continues to own candidate validation, source reconstruction, archive
preparation, and registry classification.

### 1.1. Ratify the contracts that callers and shared components must agree

This step answers whether Lading, shared-actions, and callers can identify the
same candidate and divide authority without interpreting each other's internal
state. Its decisions fix the interfaces used by subsequent steps. See
[design §§2–4](crates-io-trusted-publishing-design.md#2-requirements-and-scope).

- [ ] 1.1.1. Record the accepted component boundaries and compatibility policy.
  - Requires
    [Lading 6.1.1](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#61-prepare-a-portable-candidate-with-explicit-provenance).
  - See
    [design §1](crates-io-trusted-publishing-design.md#1-context-and-conformance-basis),
    [§2](crates-io-trusted-publishing-design.md#2-requirements-and-scope), and
    [§3](crates-io-trusted-publishing-design.md#3-ownership-and-topology).
  - Success: reviewed contracts identify caller-owned triggers, environments,
    package policy, and release decisions; shared orchestration; and Lading's
    candidate and registry behaviour. Supported execution profiles and schema
    compatibility rules remain explicit, and unresolved upstream decisions
    block their dependent behaviour.
- [ ] 1.1.2. Define the producer receipt and independent expected-identity
  contract.
  - Requires 1.1.1. See
    [design §4](crates-io-trusted-publishing-design.md#4-candidate-and-receipt-contracts)
    and [§8](crates-io-trusted-publishing-design.md#8-dependencies-and-actionable-gaps).
  - Success: versioned fixtures bind repository and source identity, workflow
    identity, producer run and original attempt, immutable artefact identity,
    and external candidate digest. The contract identifies trusted sources for
    expected values, keeps the receipt outside the candidate bundle, and
    rejects unsupported schemas. Proposed field names remain provisional until
    the upstream caller contract agrees them.

### 1.2. Install the reviewed tool without depending on candidate code

This step answers whether every job can obtain the same reviewed Lading
implementation from a closed installation profile. Its outcome establishes the
executable boundary for rehearsal and subsequent publishing jobs. See
[design §5.1](crates-io-trusted-publishing-design.md#51-install-lading) and
[§7](crates-io-trusted-publishing-design.md#7-security-and-policy).

- [ ] 1.2.1. Implement closed installation-profile validation.
  - Requires 1.1.1. See
    [design §5.1](crates-io-trusted-publishing-design.md#51-install-lading).
  - Success: the profile records the exact Lading distribution, complete wheel
    dependency set, Python runtime, and their integrity expectations. Fixtures
    reject missing hashes, floating versions, unapproved sources, source builds,
    and arbitrary caller-supplied requirement strings. Task 2.4.4 selects and
    qualifies the released distribution with candidate commands.
- [ ] 1.2.2. Deliver the isolated `install-lading` composite.
  - Requires 1.2.1. See
    [design §5.1](crates-io-trusted-publishing-design.md#51-install-lading) and
    [§7](crates-io-trusted-publishing-design.md#7-security-and-policy).
  - Success: the installer verifies the complete profile and exposes the
    installed executable without executing candidate hooks or resolving
    additional packages. Helpers come from the pinned action path. Publishing
    jobs neither read nor write shared mutable caches, and installation failures
    cannot silently select a different tool or runtime.

### 1.3. Produce one retained candidate and an immutable GitHub handoff

This step answers whether preparation can produce the same portable input for
rehearsal and release callers. Its output supplies the exact candidate and
producer evidence consumed by admission. See
[design §5.2](crates-io-trusted-publishing-design.md#52-prepare-crates-releaseyml).

- [ ] 1.3.1. Deliver credential-free preparation through the reusable workflow.
  - Requires 1.1.2, 1.2.2, and
    [Lading 6.1.5](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#61-prepare-a-portable-candidate-with-explicit-provenance).
  - See
    [design §5.2](crates-io-trusted-publishing-design.md#52-prepare-crates-releaseyml).
  - Success: `prepare-crates-release.yml` resolves the expected source and
    approved preparation profile, invokes Lading preparation, and requires its
    strict successful report. Rehearsal remains the default. The job has no
    OIDC or write permissions and retains no checkout credentials. Lading
    6.1.3 and its 5.2.2 prerequisite supply safe source reconstruction.
- [ ] 1.3.2. Retain the exact candidate and persist its producer receipt.
  - Requires 1.3.1. See
    [design §4.2](crates-io-trusted-publishing-design.md#42-producer-receipt) and
    [§5.2](crates-io-trusted-publishing-design.md#52-prepare-crates-releaseyml).
  - Success: upload returns an immutable artefact identity for the sealed
    bundle, and the separate receipt records that identity with its producer
    context and candidate digest. Failed uploads, replaced artefacts, name-only
    selection, or an incomplete preparation report cannot produce an admissible
    handoff. The workflow never appends transport data to the sealed bundle.
- [ ] 1.3.3. Translate strict preparation evidence into reusable workflow
  outputs and retained diagnostics.
  - Requires 1.3.2. See
    [design §5.2](crates-io-trusted-publishing-design.md#52-prepare-crates-releaseyml)
    and [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: caller outputs identify the candidate, receipt, and producer using
    the agreed contract. Missing, truncated, failed, or identity-mismatched
    reports fail the job. Cancellation cannot leave outputs that claim success,
    and retained diagnostics contain no credentials or candidate-executable
    instructions.

### 1.4. Admit and rehearse the original candidate using read-only authority

This step answers whether GitHub evidence and Lading reports can reject an
untrusted or stale handoff before publishing becomes possible. Its refusal and
rerun cases define the admission contract used in phase 2. See
[design §4.3](crates-io-trusted-publishing-design.md#43-admission-and-reruns)
and
[§6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling).

- [ ] 1.4.1. Implement the read-only producer resolver and candidate admission
  adapter.
  - Requires 1.1.2, 1.3.2, and
    [Lading 6.1.2](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#61-prepare-a-portable-candidate-with-explicit-provenance)
    for agreed integrity fixtures.
  - See
    [design §4.3](crates-io-trusted-publishing-design.md#43-admission-and-reruns).
  - Success: trusted caller context, preparation outputs, and read-only GitHub
    metadata establish the expected producer. Release admission requires an
    approved tag push; rehearsal admission requires the caller-approved
    pull-request or manual-dispatch source and never authorizes publication.
    The adapter downloads the exact artefact, enforces bounded extraction and
    transport integrity, and compares manifest bytes with the independently
    supplied digest. It requests no OIDC token and executes no candidate code.
    Full candidate validation uses the proposed public survey command in
    1.4.3; the adapter assumes no separate validation command or private
    Lading imports.
- [ ] 1.4.2. Preserve the original producer receipt across partial reruns.
  - Requires 1.3.3 and 1.4.1. See
    [design §4.3](crates-io-trusted-publishing-design.md#43-admission-and-reruns)
    and [§6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling).
  - Success: a later job attempt retrieves the original admitted artefact by
    its receipt, without deriving a new producer attempt or selecting the
    latest matching name. A fresh preparation creates a fresh receipt and
    admission. Expired, missing, or substituted artefacts fail closed.
- [ ] 1.4.3. Expose credential-free survey and strict report translation.
  - Requires 1.4.1 and
    [Lading 6.2.3 and 6.2.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#62-survey-and-verify-candidates-without-release-credentials).
  - See
    [design §5.3](crates-io-trusted-publishing-design.md#53-publish-crates-io)
    and [§6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling).
  - Success: rehearsal reports the complete candidate's registry state using
    Lading's strict schema. An exit-zero survey with a refusal action still
    refuses progression. The adapter preserves unknown, conflicting, yanked,
    and incomplete outcomes without recreating registry classification or
    treating a saved observation as permission for a later upload.
- [ ] 1.4.4. Prove the rehearsal workflow's permission and handoff contracts.
  - Requires 1.3.3, 1.4.2, and 1.4.3. See
    [design §5.6](crates-io-trusted-publishing-design.md#56-crates-release-contracts)
    and [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: contract fixtures reject publishing authority in preparation or
    rehearsal, untrusted workflow sources, receipt mismatches, and incomplete
    reports. A representative library and application each complete the
    rehearsal path with one exact candidate. Library callers supply no binary
    artefacts or GitHub release assets.

### 1.5. Check what a fresh consumer resolves before publishing

This step answers whether each published library builds at its declared minimum
Rust version for a consumer that inherits nothing from its repository. It needs
no Lading capability and can proceed beside steps 1.1–1.4. See
[design §5.7](crates-io-trusted-publishing-design.md#57-fresh-consumer).

- [x] 1.5.1. Deliver the `fresh-consumer` action.
  - See
    [design §5.7](crates-io-trusted-publishing-design.md#57-fresh-consumer) and
    [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: an offline fixture whose resolver-3 control passes fails under
    resolver 2 and names the incompatible dependency; the corrected fixture
    passes. No input changes the toolchain, resolver, substituted archives, or
    canary.
- [ ] 1.5.2. Pilot the check on pgtestkit.
  - Requires 1.5.1.
  - Success: published 0.9.0 with `diesel-support` on Rust 1.94.0 fails and
    names `smallvec`, or the registry's change is recorded; a corrected
    candidate passes. The pilot shows whether repackaging in CI reproduces the
    checked digest, and records the job's duration.
- [ ] 1.5.3. Pilot sibling substitution on ortho_config.
  - Requires 1.5.1.
  - Success: the crates released together resolve to each other's candidate
    archives, every declared selection is reported, and default, no-default,
    and optional-dependency selections are covered.
- [ ] 1.5.4. Run the check weekly and track failures in one issue.
  - Requires 1.5.2. See
    [design §5.7.6](crates-io-trusted-publishing-design.md#576-when-and-where-it-runs).
  - Success: a scheduled failure opens an issue, a later failure adds a comment
    to it, and a failure after it is closed opens a new one.

## 2. Publish and finalize verified crates.io releases

Idea: if a caller can publish only an admitted retained candidate,
independently verify the resulting registry state, and finalize matching GitHub
evidence, the shared components can replace Wireframe's and Netsuke's
crate-specific orchestration while preserving their different release policies.

This phase adds the narrow publishing job and recovery path, then qualifies the
complete contract before adopter migration. Callers retain their protected
environment, trusted publisher registration, trigger policy, and release
authorization. Successful publication remains distinct from independent
verification and successful GitHub finalization.

### 2.1. Publish the admitted archives with bounded, recoverable authority

This step answers whether a single privileged job can publish without building
candidate code or guessing after a partial failure. Its outcomes determine
which paths may proceed to independent verification. See
[design §5.3](crates-io-trusted-publishing-design.md#53-publish-crates-io) and
[§6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling).

- [ ] 2.1.1. Gate trusted publishing on current admission and pre-authentication
  survey results.
  - Requires 1.2.2, 1.4.3, and
    [Lading 6.3.1](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#63-publish-one-retained-archive-without-executing-candidate-code).
  - See
    [design §5.3](crates-io-trusted-publishing-design.md#53-publish-crates-io)
    and [§7](crates-io-trusted-publishing-design.md#7-security-and-policy).
  - Success: full candidate and upload-metadata validation precedes conditional
    token exchange through the pinned official authentication action. The
    publisher refuses any receipt whose intent is not `release`. A fresh
    all-identical result records an eligible no-upload path without exchanging
    a token. Refused, incomplete, or stale evidence cannot authorize an upload;
    first-crate bootstrap remains outside the automated path.
- [ ] 2.1.2. Deliver `publish-crates-io` for exact retained-archive publication.
  - Requires 2.1.1 and
    [Lading 6.3.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#63-publish-one-retained-archive-without-executing-candidate-code).
  - See
    [design §5.3](crates-io-trusted-publishing-design.md#53-publish-crates-io)
    and [§7](crates-io-trusted-publishing-design.md#7-security-and-policy).
  - Success: the caller-owned protected job invokes the installed publisher
    against the admitted bytes and supplies credentials only through the fixed
    credential boundary. Trusted action helpers require no consumer checkout,
    build hooks, or mutable shared caches. The adapter enforces bounded job and
    invocation budgets and distinguishes accepted uploads from verified state.
- [ ] 2.1.3. Preserve train outcomes through expiry, cancellation, and ambiguous
  upload recovery.
  - Requires 2.1.2 and
    [Lading 6.4.3 and 6.4.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#64-resume-an-ordered-release-train-after-partial-failure).
  - See
    [design §6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling)
    and [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: strict results retain completed, unresolved, and unattempted
    crates. A fresh job reuses the same admitted candidate and obtains fresh
    authority only when required. Fixtures prove that token expiry, a lost
    response, or cancellation never triggers blind upload retries, automatic
    credential refresh, repackaging, or a long-lived-token fallback.

- [ ] 2.1.4. Gate upload on the fresh-consumer report.
  - Requires 1.5.1, 2.1.1, and 2.1.2. See
    [design §5.7.5](crates-io-trusted-publishing-design.md#575-report-and-evidence).
  - Success: `fresh-consumer-admit` runs before upload, and the publisher
    compares the report's archive digests with the admitted candidate. A
    missing, failed, or mismatched report blocks publication.

### 2.2. Verify remote bytes and consumer usability in independent jobs

This step answers whether the published candidate is both present in the
registry and usable by a fresh consumer. Separate jobs prevent candidate build
code from changing the registry evidence consumed by finalization. See
[design §5.4](crates-io-trusted-publishing-design.md#54-verify-crates-releaseyml).

- [ ] 2.2.1. Deliver the independent registry-verification job.
  - Requires 1.4.2, 1.4.3, and
    [Lading 6.2.3 and 6.2.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#62-survey-and-verify-candidates-without-release-credentials).
  - See
    [design §5.4](crates-io-trusted-publishing-design.md#54-verify-crates-releaseyml).
  - Success: `verify-crates-release.yml` independently admits the same receipt
    and checks every crate's bytes, index readiness, and yank state. The registry
    job needs no publishing credential, OIDC permission, source checkout, or
    candidate execution and retains a complete strict verification report.
- [ ] 2.2.2. Add isolated consumer smoke profiles to the verification workflow.
  - Requires 1.5.1 and 2.2.1. See
    [design §5.4](crates-io-trusted-publishing-design.md#54-verify-crates-releaseyml)
    and [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: a separate job runs `fresh-consumer` with `source: registry`
    against the exact released versions, using each library's declaration.
    Candidate build code cannot alter the registry job's report, and library
    profiles require no binary release inventory.
- [ ] 2.2.3. Gate verification results on explicit successful lifecycle paths.
  - Requires 2.1.3, 2.2.1, and 2.2.2. See
    [design §6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling)
    and [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: a successful publisher job returns `published` or `identical`,
    then the workflow requires registry verification and consumer smoke success.
    Only authentication and upload steps skip on the all-identical path. Failed
    preparation, a skipped publisher job, cancellation, absent reports, and
    incomplete reports cannot satisfy the gate. Every result binds to one
    candidate.

### 2.3. Finalize only the verified candidate and its exact release inventory

This step answers whether GitHub finalization can recover independently after
crates.io publication without replacing release evidence. Its output completes
the caller's release while preserving the irreversible registry outcome. See
[design §5.5](crates-io-trusted-publishing-design.md#55-finalize-crates-release).

- [ ] 2.3.1. Revalidate receipts and release evidence in a read-only admission
  job before finalization.
  - Requires 2.2.3. See
    [design §5.5](crates-io-trusted-publishing-design.md#55-finalize-crates-release)
    and [§7](crates-io-trusted-publishing-design.md#7-security-and-policy).
  - Success: admission independently checks candidate identity, successful
    registry and smoke evidence, current tag target, and any caller-required
    asset inventory. Forged or mismatched receipts and missing evidence block
    the subsequent write job. No OIDC or write permission is needed to perform
    these checks.
- [ ] 2.3.2. Deliver the narrow `finalize-crates-release` write operation.
  - Requires 2.3.1. See
    [design §5.5](crates-io-trusted-publishing-design.md#55-finalize-crates-release).
  - Success: the caller's finalizer job uses narrowly scoped `contents: write`
    authority and no OIDC. It binds a new draft to the candidate identity
    before any asset upload, refuses an unbound draft, rechecks the bound tag
    and exact asset inventory before effects, rechecks and reads back
    promotion, and refuses conflicting existing assets without clobbering them.
    Every release retains the mandatory candidate-identity asset; optional and
    binary inventories may remain empty for library callers. An existing public
    release without the identity binding fails admission.
- [ ] 2.3.3. Prove recovery after partial GitHub finalization.
  - Requires 2.1.3 and 2.3.2. See
    [design §6](crates-io-trusted-publishing-design.md#6-lifecycle-and-failure-handling)
    and [§9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: fixtures cover release creation failure, interrupted asset upload,
    matching assets, conflicting assets, a different candidate at the same
    source commit, and a moved tag. Finalizer-only reruns reject registry
    evidence from an earlier attempt. Rerunning verification and dependent jobs
    supplies fresh evidence for the retained candidate and resumes matching
    GitHub work without repackaging or undoing accepted crates.io uploads.

### 2.4. Qualify the complete caller contract before production release

This step answers whether the shared components preserve their boundary across
real workflow composition and the released Lading interface. Its evidence gates
adopter migration and the corresponding upstream completion record. See
[design §5.6](crates-io-trusted-publishing-design.md#56-crates-release-contracts).

The dependency contract in
[design §8](crates-io-trusted-publishing-design.md#8-dependencies-and-actionable-gaps)
and verification obligations in
[design §9](crates-io-trusted-publishing-design.md#9-verification-obligations)
define the qualification boundary.

- [ ] 2.4.1. Extend `crates-release-contracts` across the complete workflow
  dependency graph.
  - Requires 1.4.4, 2.1.3, 2.2.3, and 2.3.2. See
    [design §5.6](crates-io-trusted-publishing-design.md#56-crates-release-contracts)
    and [§7](crates-io-trusted-publishing-design.md#7-security-and-policy).
  - Success: read-only resolution checks pinned workflows, actions, and helper
    sources without an OIDC-based resolver. Fixtures reject unsafe triggers,
    wrong environments, expanded permissions, caller-supplied executable hooks,
    missing repository-wide serialization, mutable privileged dependencies,
    receipt bypasses, and weak finalization conditions.
- [ ] 2.4.2. Qualify cross-boundary refusal and recovery on hosted workflows.
  - Requires 2.3.3, 2.4.1, and
    [Lading 6.4.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#64-resume-an-ordered-release-train-after-partial-failure).
  - See
    [design §9](crates-io-trusted-publishing-design.md#9-verification-obligations).
  - Success: hosted evidence covers artefact identity and original attempts,
    environment and permission placement, conditional authentication, report
    isolation, cancellation, and finalization gates alongside Lading's registry
    fixtures. Record which properties local emulation cannot prove. Tests use
    controlled fixtures and do not publish production crate versions.
- [ ] 2.4.3. Document supported caller profiles, recovery, and pin maintenance.
  - Requires 2.4.2. See
    [design §8](crates-io-trusted-publishing-design.md#8-dependencies-and-actionable-gaps)
    and [§10](crates-io-trusted-publishing-design.md#10-compatibility-and-adoption).
  - Success: versioned usage examples cover library and application callers,
    per-crate trusted publisher registration, environment and serialization
    policy, original-receipt reruns, missing artefacts, and finalization repair.
    Maintainer guidance identifies ownership of runtime and wheel locks,
    compatible schema upgrades, revocation, and credential-free diagnostics.
- [ ] 2.4.4. Release the qualified shared contract against the installable
  Lading candidate interface.
  - Requires 1.2.2, 2.4.3,
    [Lading 6.5.2](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#65-ship-an-installable-candidate-contract-alongside-the-existing-command),
    and
    [Lading 6.6.1](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#66-adopt-the-contract-through-shared-github-orchestration).
  - See
    [design §8](crates-io-trusted-publishing-design.md#8-dependencies-and-actionable-gaps)
    and [§10](crates-io-trusted-publishing-design.md#10-compatibility-and-adoption).
  - Success: the locked distribution installs without a source checkout,
    exposes the agreed commands and schemas, and passes the published caller
    fixtures plus shared workflow qualification. The shared release records
    immutable implementation pins and compatible profiles. Its evidence
    completes the external work mirrored by Lading 6.6.2; that mirror is not an
    incoming dependency.

### 2.5. Migrate library and application callers without merging their policy

This step answers whether the same released infrastructure serves Wireframe and
Netsuke while keeping binary distribution optional. The library migration
qualifies the narrow contract before application release integration. See
[design §10](crates-io-trusted-publishing-design.md#10-compatibility-and-adoption).

- [ ] 2.5.1. Migrate Wireframe's crate release path to the shared contract.
  - Requires 2.4.4. See
    [design §10](crates-io-trusted-publishing-design.md#10-compatibility-and-adoption)
    and the completion mirror
    [Lading 6.6.3](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#66-adopt-the-contract-through-shared-github-orchestration).
  - Success: a Wireframe pull request replaces its local crate orchestration
    while preserving crate selection and smoke policy. Rehearsal, a fresh
    two-crate train, and partial-resume evidence validate the pinned shared
    contract. Normal repository release authorization governs any live publish;
    this task does not authorize one. Completion supplies Lading 6.6.3 evidence.
- [ ] 2.5.2. Migrate Netsuke's crates.io lane while retaining binary admission
  and distribution policy.
  - Requires 2.4.4 and 2.5.1. See
    [design §10](crates-io-trusted-publishing-design.md#10-compatibility-and-adoption)
    and the completion mirror
    [Lading 6.6.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#66-adopt-the-contract-through-shared-github-orchestration).
  - Success: a Netsuke pull request replaces the crate uploader, preserves the
    candidate digest through publication and verification, and retains its
    binary checks and asset policy. Shared refusal and recovery evidence covers
    the application path without introducing binary inputs for library callers.
    Completion supplies Lading 6.6.4 evidence.
