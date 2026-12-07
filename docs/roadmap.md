# Shared-actions roadmap

This roadmap introduces the proposed Python release preparation programme. The
inspected repository had no canonical roadmap; this document does not recast
existing actions or unrelated work as unfinished tasks. Its architectural
source is the [Python release design](python-release-preparation-design.md),
with repository-specific outcomes in the
[adoption guide](python-release-adoption-guide.md). Existing decisions remain in
[the architecture decision records](adrs/).

The Goals, Ideas, Steps, Tasks (GIST) structure makes each phase a testable
idea, each step a workstream that resolves a delivery question, and each
checkbox a review-sized implementation task. Dependencies use dotted task
numbers. The roadmap promises no dates. All tasks remain proposed and
unchecked; design acceptance does not mean implementation, verification, action
release, or consumer deployment.

Unit, behavioural, property, and negative-control checks belong inside their
implementation tasks. Dedicated end-to-end tasks below cover multi-system
interactions that exceed one component. PYR, G, and V identifiers refer to the
design's requirements, gaps, and verification obligations.

## 1. Establish a usable preparation contract

Idea: explicit identity, inventory, and receipt contracts can support both pure
Python and native packages without moving package policy or publishing
authority into shared-actions.

This foundational phase produces a credential-free preparation path. It closes
G-1 and provides a useful outcome before any registry mutation exists.

### 1.1. Settle the extraction boundary

Determine which contracts need shared enforcement and which remain caller
policy. The outcome fixes the scope used by every subsequent stage.

- [ ] 1.1.1. Record the accepted action boundaries and publication invariants in
  an architecture decision record.
  - See
    [design §§1–3](python-release-preparation-design.md#1-decision-and-conformance-basis)
    and [§7](python-release-preparation-design.md#7-alternatives-migration-and-compatibility).
  - Success: record local PyPA authority, the separate draft checkpoint, v1
    destination scope, public-release immutability, and explicit deferred work;
    reconcile the accepted approach with issue #527 without closing its
    implementation work prematurely.
- [ ] 1.1.2. Define and validate policy, manifest, producer-receipt, and outcome
  schemas with representative pure and native fixtures.
  - Requires 1.1.1.
  - See
    [design §4](python-release-preparation-design.md#4-identity-inventory-and-evidence-contracts)
    and [§8](python-release-preparation-design.md#8-verification-obligations-and-open-gaps).
  - Success: distinguish trusted expected inventory from observed files,
    distribution/archive/manifest digests, and raw observations from verified
    claims; reject unknown schema versions and conflicting identity fields.

### 1.2. Retain validated distributions without publishing

Prove that callers can replace their preparation plumbing while keeping their
builds and probes. This provides the first adopter-ready capability.

- [ ] 1.2.1. Implement `validate-python-release` with literal tag policy,
  normalized Python metadata, and explicit Cargo workspace version resolution.
  - Requires 1.1.2.
  - See
    [design §4.1](python-release-preparation-design.md#41-trusted-policy-and-archive-inspection).
  - Success: accept the documented normalized prerelease case; reject a wrong
    tag, package name, source SHA, or inherited version. No package import or
    network mutation occurs.
- [ ] 1.2.2. Implement `collect-python-dist` and its archive metadata adapter.
  - Requires 1.2.1.
  - See
    [design §§4.1–4.2](python-release-preparation-design.md#41-trusted-policy-and-archive-inspection).
  - Success: retain an explicit complete wheel/sdist inventory by exact
    artefact IDs; reject duplicate names, missing slots, unsafe archive paths,
    contradictory metadata, and digest substitution. Include V-2 witnesses.
- [ ] 1.2.3. Publish the preparation interfaces and a tested preparation-only
  consumer example with pinned tool/build constraints.
  - Requires 1.2.2.
  - See
    [design §3.2](python-release-preparation-design.md#32-stage-action-contracts)
    and [adoption §2.2](python-release-adoption-guide.md#22-land-preparation-without-publication).
  - Success: a caller retains a manifest and receipt using read permissions
    only; action documentation states exact inputs, outputs, failure behaviour,
    and version pins. Keep private helper refactoring atomic with its callers.

## 2. Publish and recover a pure Python canary

Idea: the same validated distribution set can reach PyPI and GitHub through
shared reconciliation while a local publisher retains authority and retries
converge without rebuilding.

This slice delivers the complete dual-destination lifecycle for a disposable
pure Python package. It closes the initial G-2/G-3 scope before production
adopters change their release graphs.

### 2.1. Select canonical bytes from authenticated observations

Establish whether the reference pipelines' complementary guarantees compose.
The resulting snapshot must be safe to inspect without destination writes.

- [ ] 2.1.1. Implement bounded PyPI/GitHub observation adapters with complete
  inventory, actual-byte hashing, and explicit absence/unknown/invalid states.
  - Requires 1.2.2.
  - See
    [design §5.1](python-release-preparation-design.md#51-deterministic-canonical-byte-selection).
  - Success: exercise pagination, redirects, rate limits, malformed responses,
    and fetch limits; an unavailable destination never creates a fresh-upload
    plan. Verify actual draft visibility with draft-capable credentials while
    the adapter makes no writes. Keep index URLs out of package constants.
- [ ] 2.1.2. Implement cryptographic provenance admission and grouped-subject
  coverage using a reviewed GitHub CLI revision.
  - Requires 2.1.1.
  - See
    [design §4.3](python-release-preparation-design.md#43-cryptographic-admission-and-complete-coverage)
    and [§6.2](python-release-preparation-design.md#62-source-identity-and-signer-migration).
  - Success: satisfy V-4's real-verifier and negative controls, including exact
    filename/digest coverage, source SHA, signer revision, and unused subjects.
- [ ] 2.1.3. Implement the PyPI publication-evidence adapter with a pinned
  verification library and explicit local publisher policy.
  - Requires 2.1.2.
  - See
    [design §4.3](python-release-preparation-design.md#43-cryptographic-admission-and-complete-coverage).
  - Success: verify the Integrity API's per-file publish predicate, subject,
    digest, and authenticated local source/workflow claims; valid shared build
    evidence cannot compensate for missing or wrong publication evidence.
- [ ] 2.1.4. Implement the pure reconciler and `snapshot-python-release`.
  - Requires 2.1.3.
  - See
    [design §5.1](python-release-preparation-design.md#51-deterministic-canonical-byte-selection).
  - Success: exercise V-3's finite state partitions and bounded generated
    sequences through the actual core; equal existing bytes converge, different
    existing bytes conflict, and accepted existing bytes may supersede a
    different fresh build. Record reached states and bounds.

### 2.2. Checkpoint accepted bytes before a local publisher runs

Prove that probe success applies to the selected artefacts and that publication
can start from a retained handoff without executing package code.

- [ ] 2.2.1. Implement current-run probe-result binding and the recovered-byte
  revalidation handoff.
  - Requires 2.1.4.
  - See
    [design §4.4](python-release-preparation-design.md#44-bind-package-probes-to-selected-bytes).
  - Success: authenticate exact input artefact/digest and successful producer
    jobs across attempts; reject a JSON success flag or fresh A's result for
    canonical B. Re-probe recovered files in an unprivileged job.
- [ ] 2.2.2. Implement `checkpoint-python-release` with guarded draft creation
  and missing-asset uploads.
  - Requires 2.2.1.
  - See
    [design §5.2](python-release-preparation-design.md#52-checkpoint-stage-and-finalize).
  - Success: retain the canonical manifest, distributions, and original
    evidence before publication; reject changed observations without clobber
    and preserve immutable public releases. A complete public GitHub release
    may supply a read-only checkpoint; an empty upload stub stops recovery.
- [ ] 2.2.3. Implement `stage-pypi-upload` with a distribution-only output
  directory and a verified missing-file count.
  - Requires 2.2.2.
  - See
    [design §5.2](python-release-preparation-design.md#52-checkpoint-stage-and-finalize).
  - Success: recheck current index bytes, omit matching existing distributions,
    and exclude manifests, bundles, and executable helpers; empty staging does
    not declare release success.
- [ ] 2.2.4. Add the local caller publisher example and workflow authority
  contract checks.
  - Requires 2.2.3.
  - See
    [design §§3.3 and 6.1](python-release-preparation-design.md#33-execution-order-and-permissions).
  - Success: keep direct PyPA invocation, hosted Ubuntu, matching environment,
    minimal permissions, and non-cancelling tag concurrency. V-1 rejects a
    reusable/composite publisher and a package hook in the privileged job.
    Confirm provider-enforced release immutability during adoption setup.

### 2.3. Verify convergence through an interrupted canary

Determine whether the combined lifecycle survives real service boundaries,
including partial upload and lost responses. This gates publication of the full
action family for production adoption.

- [ ] 2.3.1. Implement `finalize-python-release` and the proved no-op outcome.
  - Requires 2.2.4.
  - See
    [design §§5.2–5.3](python-release-preparation-design.md#52-checkpoint-stage-and-finalize).
  - Success: verify complete distribution and approved asset inventories,
    destination digests, source/build evidence, and PyPI publication evidence
    before undrafting; an unacceptable public release fails without writes.
- [ ] 2.3.2. Implement `release-telemetry` and bounded recovery diagnostics.
  - Requires 2.3.1.
  - See
    [design §5.3](python-release-preparation-design.md#53-retry-and-retention-contract).
  - Success: summaries identify phase, receipt, outcome, counts, and timing
    without credentials; a summary failure neither masks an underlying error
    nor changes an otherwise accepted release result.
- [ ] 2.3.3. Run the multi-system TestPyPI/GitHub canary and release the full
  stage action family with tested examples.
  - Requires 2.3.2.
  - See
    [design §8.1](python-release-preparation-design.md#81-acceptance-evidence)
    and [adoption §2.5](python-release-adoption-guide.md#25-rehearse-recovery-before-production-cutover).
  - Success: discharge V-1/V-5 for the canary, including partial upload, lost
    response, concurrent equal/conflicting bytes, delayed visibility, and
    unchanged artefact IDs across attempts. Retain evidence and action pins;
    verify server rejection after concurrent undraft. Never count a mocked
    registry as the real-service experiment.

## 3. Recover native releases and share orchestration

Idea: the pure-Python contract can cover mixed and per-interpreter native
inventories, then reduce workflow duplication without weakening source, signer,
or recovery guarantees.

This phase extends a working lifecycle. It closes remaining G-2/G-3 scope and
tests the G-5 signer transition before consumers rely on reusable orchestration.

### 3.1. Admit retained artefacts across runs

Determine which recovery evidence survives Actions artefact expiry. This
extends admission deliberately instead of trusting user-supplied receipts.

- [ ] 3.1.1. Implement cross-run receipt admission against authenticated
  producer repository/run/job metadata and immutable artefact identity.
  - Requires 2.3.3.
  - See
    [design §§4.2 and 5.3](python-release-preparation-design.md#42-manifests-and-producer-receipts).
  - Success: accept a selected authorized producer with matching source,
    policy, and hashes; reject arbitrary receipts, foreign runs, changed tags,
    wrong artefact IDs, and unverified historical probe claims. Enforce the
    publisher run's source claims and distinguish the same-run rerun window.
- [ ] 3.1.2. Implement remote-copy recovery after artefact expiry with complete
  evidence admission and canonical re-probing.
  - Requires 3.1.1.
  - See
    [design §5.3](python-release-preparation-design.md#53-retry-and-retention-contract).
  - Success: recover only the exact canonical inventory from verified remote
    copies; a missing original file or incomplete provenance stops recovery
    without rebuilding or changing the release identity.

### 3.2. Migrate the reference native pipelines

Prove that distribution-specific acceptance remains local while shared logic
retains the strongest reference guarantees. Each migration is independently
reviewable and records its first new-policy release.

- [ ] 3.2.1. Adopt the stage actions in Cuprum while preserving pure/native
  metadata parity, stable-ABI coverage, native pump, and fallback probes.
  - Requires 2.3.3.
  - See
    [design §§2.1 and 7](python-release-preparation-design.md#21-reuse-and-gaps-in-the-existing-pipelines).
  - Success: enforce source-digest and complete-evidence checks on every
    carried file, validate the selected canonical bytes, and explicitly adopt
    immutable public-release semantics without rewriting historic evidence.
- [ ] 3.2.2. Adopt the stage actions in FemtoLogging with its interpreter and
  platform inventory and local native/HTTP/sdist probes.
  - Requires 2.3.3.
  - See
    [design §§2.1 and 4.3](python-release-preparation-design.md#21-reuse-and-gaps-in-the-existing-pipelines).
  - Success: replace structural-only provenance admission with cryptographic
    checks, preserve complete subject coverage and original grouped bundles,
    and reject a missing matrix leg before publication. Retain caller-owned
    acceptance, including the documented Python 3.12/picologging migration
    baseline; its unavailability remains unresolved release acceptance.

### 3.3. Extract orchestration after the contracts stabilize

Determine whether reusable workflows remove duplication without broadening
authority. The result informs optional consumer migration from stage actions.

- [ ] 3.3.1. Implement reusable preparation orchestration using its own pinned
  workflow repository/SHA for helper checkout.
  - Requires 3.2.1 and 3.2.2.
  - See
    [design §§3.1 and 6.2](python-release-preparation-design.md#31-proposed-repository-layout).
  - Success: a pinned caller continues to execute pinned helpers after main
    advances, and source discovery works without OIDC. Package builds/probes
    remain local and no PyPI publishing job enters the reusable workflow.
- [ ] 3.3.2. Qualify the reusable attester's explicit new/legacy signer policy.
  - Requires 3.3.1.
  - See
    [design §6.2](python-release-preparation-design.md#62-source-identity-and-signer-migration).
  - Success: enforce caller source identity separately from shared signer
    path/SHA, reject wrong-source and wrong-signer fixtures, and restrict legacy
    acceptance to designated releases. The PyPI publisher identity stays local.
- [ ] 3.3.3. Implement the reusable finalization workflow over the accepted
  stage and receipt contracts.
  - Requires 3.3.1.
  - See
    [design §3.1](python-release-preparation-design.md#31-proposed-repository-layout)
    and [§5.2](python-release-preparation-design.md#52-checkpoint-stage-and-finalize).
  - Success: consume exact caller artefacts, enforce both evidence policies,
    preserve public-release immutability, and grant no OIDC permission.

## 4. Adopt the contract in the four worked repositories

Idea: the same release contract can serve a mature reconciled package, a CLI, a
GitHub-only package, and a new native package without a universal builder or an
implicit change in publication policy.

These workstreams are independent except for their explicit prerequisites.
Stilyagi's unresolved project identity blocks its production publisher only; it
does not block the other adopters or its own preparation checks.

### 4.1. Preserve Falcon-Pachinko's existing guarantees

Use the most mature pure-Python adopter to detect regressions in extraction.
Its successful migration validates preservation of strict evidence checks.

- [ ] 4.1.1. Replace Falcon-Pachinko's duplicated stages and qualify its local
  publisher on hosted Ubuntu.
  - Requires 2.3.3.
  - See
    [design §7](python-release-preparation-design.md#7-alternatives-migration-and-compatibility)
    and [adoption §5](python-release-adoption-guide.md#5-adopt-preparation-for-falcon-pachinko).
  - Success: retain archive and isolated-install probes, exact cryptographic
    name/digest/source checks, immutable public releases, and historic bundle
    names; record build constraints and the remaining issue #230 decision.

### 4.2. Strengthen Lading's own Python distribution

Prove the contract works for a Python 3.14 CLI independently of Lading's
proposed Rust candidate product. This avoids a circular product prerequisite.

- [ ] 4.2.1. Add Lading's tag/metadata gate, retained pure distributions, and
  isolated installed-CLI acceptance profile.
  - Requires 1.2.3.
  - See
    [design §4](python-release-preparation-design.md#4-identity-inventory-and-evidence-contracts)
    and [adoption §6](python-release-adoption-guide.md#6-adopt-preparation-for-lading).
  - Success: use Python package metadata rather than the example Cargo
    workspace; verify the retained wheel and sdist-derived wheel with
    `lading --help` and a non-publishing fixture command.
- [ ] 4.2.2. Replace Lading's filename-only release path with the attested
  reconciled lifecycle and direct local PyPA publisher.
  - Requires 4.2.1 and 2.3.3.
  - See
    [design §§5–6](python-release-preparation-design.md#5-reconciliation-publication-and-recovery)
    and [adoption §6](python-release-adoption-guide.md#6-adopt-preparation-for-lading).
  - Success: verify equal destination bytes and publication evidence, recover
    without rebuilding, and preserve the final-Cuprum dependency policy. No
    Lading phase 6 crate command is a prerequisite.

### 4.3. Let rust-prover-tools adopt preparation independently

Separate improved package preparation from choosing a new publication target.
The first task remains useful even if PyPI adoption does not proceed.

- [ ] 4.3.1. Prepare rust-prover-tools on Python 3.14 with a wheel, sdist,
  manifest, and isolated CLI probe while retaining its local GitHub lifecycle.
  - Requires 1.2.3.
  - See
    [design §7](python-release-preparation-design.md#7-alternatives-migration-and-compatibility)
    and [adoption §4](python-release-adoption-guide.md#4-adopt-preparation-for-rust-prover-tools).
  - Success: update the 3.13 workflow contract, validate `prover-tools --help`
    without prover installation, and preserve existing collision/no-op tests.
- [ ] 4.3.2. Implement the optional dual-target cutover after the repository
  explicitly chooses PyPI publication.
  - Requires 4.3.1 and 2.3.3.
  - See
    [design §§6–7](python-release-preparation-design.md#6-external-trust-boundaries)
    and [adoption §4](python-release-adoption-guide.md#4-adopt-preparation-for-rust-prover-tools).
  - Success: register the local publisher, deliberately expand the exact
    wheel-only GitHub inventory for sdist/manifest/evidence, and pass the
    TestPyPI recovery rehearsal before production activation.

### 4.4. Prepare Stilyagi before activating its publisher

Prove native preparation independently of project-name ownership. The resulting
evidence informs the production support and publication decision.

- [ ] 4.4.1. Add Stilyagi's explicit native wheel inventory, sdist, inherited
  Cargo version check, and retained-artefact installed-wheel probes.
  - Requires 1.2.3.
  - See
    [design §4](python-release-preparation-design.md#4-identity-inventory-and-evidence-contracts)
    and [adoption §3](python-release-adoption-guide.md#3-adopt-preparation-for-stilyagi).
  - Success: distinguish current host smoke coverage from production platform
    promises, prove an sdist rebuild, and retain the Rust-backed Markdown
    extraction probe for every declared target.
- [ ] 4.4.2. Record the resolved distribution identity and implement Stilyagi's
  local trusted-publishing workflow after name ownership is settled.
  - Requires 4.4.1 and 2.3.3.
  - See
    [design §6.1](python-release-preparation-design.md#61-local-pypi-authority)
    and [adoption §3](python-release-adoption-guide.md#3-adopt-preparation-for-stilyagi).
  - Success: archive metadata, action inputs, and owned PyPI project agree;
    pass the recovery rehearsal and preserve the mandatory native extension.
    The existing PyPI name collision remains an external activation blocker.

## 5. Evaluate deferred extensions after the core evidence exists

Idea: broader reuse is worthwhile only if it removes measured maintenance work
without weakening the proven authority, inventory, and recovery boundaries.

These are proposed deferrals, not commitments required to complete phases 1–4.
Design acceptance must confirm their scope before implementation planning.

### 5.1. Decide whether a shared builder or historical validation is justified

Use adopter experience to identify remaining duplication and re-probing cost.
Keep speculative infrastructure out of the first release.

- [ ] 5.1.1. Evaluate a constrained pure-Python builder against the adopted
  backend and sdist/probe contracts.
  - Requires 4.1.1 and 4.2.2.
  - See
    [design §§7 and 9](python-release-preparation-design.md#7-alternatives-migration-and-compatibility).
  - Success: record a concrete reusable contract or retain caller builds;
    neither outcome authorizes a universal native matrix.
- [ ] 5.1.2. Evaluate authenticated historical probe statements only where
  recovery evidence shows repeated canonical probes impose material cost.
  - Requires 3.1.2.
  - See
    [design §§4.4 and 9](python-release-preparation-design.md#44-bind-package-probes-to-selected-bytes).
  - Success: define a verifiable tested-byte/job/policy binding before changing
    admission; no self-reported historical success receipt becomes authority.

### 5.2. Keep registry expansion an explicit design decision

Determine whether shared vocabulary merits shared machinery. A separate
registry's semantics must not enter the Python schema by implication.

- [ ] 5.2.1. Review any proposed additional-registry or Python/Rust contract
  unification against the accepted Lading candidate design at that time.
  - Requires 3.1.2.
  - See
    [design §9](python-release-preparation-design.md#9-implementation-handoff-and-deferred-scope).
  - Success: record a separately justified design or keep the contracts
    distinct; no crates.io implementation becomes a dependency of Lading's
    Python self-publication.
