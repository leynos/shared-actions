# Release candidates and crates.io trusted publishing design

**Status:** Proposed; no component in this design is implemented by this
documentation change. **Date:** 2 December 2026; fresh-consumer check added
22 December 2026. **Audience:** shared-actions maintainers, Lading maintainers,
and release owners for Wireframe and Netsuke. **Scope:** GitHub orchestration
around Lading's proposed portable candidate commands. **Delivery:**
[Crates.io trusted publishing roadmap](crates-io-trusted-publishing-roadmap.md).

Lading owns candidate construction, registry observation, and retained-archive
publication. shared-actions owns installation, GitHub artefact identity, job
orchestration, and evidence handoff. Consumer repositories own release
authorization and their acceptance checks. Lading merged its design in PR #439,
but the design and ADR-017 remain proposed and phase 6 remains unimplemented;
this document does not imply that its commands have shipped.[^1]

## 1. Context and conformance basis

Netsuke and Wireframe repeat release policy and registry helpers across
repositories. Moving those scripts unchanged would preserve conflicting
candidate formats, provenance checks, and credential boundaries. The target
combines their useful mechanisms behind one portable Lading contract and a
small GitHub adapter.

The following revisions define the inspected baseline. Accepted repository
rules govern implementation; draft designs supply proposed interfaces.

| Source                                                         | Revision and state                                         | Relevance                                                                                               |
| -------------------------------------------------------------- | ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| Lading candidate design, proposed ADR-017, and roadmap phase 6 | `553dc062a1160bd26d570c0acaa844ef56c537b1`; merged PR #439 | Candidate, report, and CLI semantics; dependencies in §8.[^1]                                           |
| shared-actions                                                 | `46fdc6895e463f3b4eb6f015cdb983ba4b4e705f`; main snapshot  | Existing actions, installer boundaries, and workflow test infrastructure.[^2]                           |
| Netsuke                                                        | `b6498432e6c263343b5a5bfaf47737360dce3d22`; main snapshot  | Retained-byte publisher, registry reconciliation, provenance, and GitHub asset reconciliation.[^3]      |
| Wireframe                                                      | `70aab1e28e75fb4daad7db5b3f112e9830ca479a`; main snapshot  | Workspace release graph, all-identical path, registry consumer smoke, and vendored Netsuke helpers.[^4] |
| df12 documentation skills                                      | `31eca2ba632481ab08b014e085392a750dfd5db1`                 | Technical design architecture contract and GIST roadmap conventions.[^5]                                |

_Table 1: Conformance basis and evidence state._

The shared-actions snapshot has no roadmap, terms of reference, or domain
context document for this subsystem. The user request supplies the scope; this
design and its roadmap propose the delivery contract. No relevant accepted
release-candidate ADR exists here. Repository action layout, immutable
dependency pins, documentation style, and action release conventions still
apply.[^6] ADR-0010 explicitly distinguishes exact-version probing from
independent digest verification; the publisher installer needs the latter
boundary.[^7]

Netsuke already uploads retained bytes, but its privileged job checks out
candidate source, derives upload metadata after authentication, and does not
compare producer attempts. Wireframe separates package, publish, verify, and
announce jobs, but selects an overwritable artefact by name and rebuilds
through Cargo in its publishing job. Its ADR020 records the existing import of
Netsuke's registry helpers. These are migration inputs, not evidence that the
target boundary already holds.[^3][^4]

This repository retains its existing binary/package actions. The new path adds
crate-specific orchestration without changing their published contracts. Three
existing helpers cannot provide the new authority checks unchanged:

- `resolve-workflow-source` requests OpenID Connect (OIDC) credentials to
  locate reusable workflow code. Preparation and smoke jobs must not gain
  `id-token: write` for that purpose.
- `determine-release-modes` treats any non-dry-run push as publication intent.
  Intent is insufficient to authorize a release tag.
- `upload-release-assets` defaults to `clobber: true`. Finalization requires
  comparison of existing bytes and refusal of conflicting assets.[^8]

## 2. Requirements and scope

These requirements derive from the requested shared infrastructure and Lading's
proposed invariants. Their identifiers link the design to the gaps and
verification obligations in §§8–9; they do not record approval.

| ID  | Required outcome                                                                                                                              | Design response                                                                                              | Verification |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ | ------------ |
| R1  | Every registry write uses the exact admitted candidate from the intended repository, source commit, tag, workflow, run, and producer attempt. | Closed receipt, independent expected values, immutable artefact IDs, and Lading digest validation (§4).      | V1           |
| R2  | No candidate-controlled executable, build, hook, or credential provider runs anywhere in the OIDC-capable job.                                | Pinned installer and helpers; source-free publisher composite (§§5.1, 5.3, 7).                               | V2           |
| R3  | A partial or ambiguous publication resumes only from current verified registry state, within one bounded credential session.                  | Lading owns reconciliation; the adapter bounds sessions and records outcomes (§§5.3, 6).                     | V3           |
| R4  | GitHub release promotion requires independent registry verification and the caller's required consumer checks for the same candidate.         | Separate verification and smoke jobs; guarded finalizer (§§5.4–5.5).                                         | V4           |
| R5  | Shared mechanics support library-only and binary-producing callers without taking over their release policy.                                  | Caller-owned trigger, environment, checks, and promotion; optional binary gates (§3).                        | V5           |
| R6  | Consumers can pin, audit, and qualify the complete installed release path against an explicit upstream contract.                              | Locked tool bootstrap, strict reports, workflow contracts, and release qualification (§§5.1, 5.6, 8–10).     | V6           |
| R7  | A published library builds at its declared minimum Rust version for a consumer that inherits nothing from the library's repository.           | One fresh-consumer check for ordinary CI, release admission, the published version, and a weekly run (§5.7). | V7           |

_Table 2: Requirements and traceability._

The supported first path targets GitHub.com, crates.io, existing registered
crates, and an ephemeral Linux publisher runner. The installer first supports
one explicitly qualified Linux target; adding other targets requires their own
locked distributions and acceptance evidence. Preparation and consumer checks
may use additional caller-approved runners without changing publisher policy.

A **candidate** is Lading's sealed manifest and archive set. A **receipt**
binds that candidate to GitHub producer outputs. **Admission** combines that
binding with caller release policy. **Verification evidence** records fresh
registry observations independently of publication. A **consumer declaration**
is a library's manifest table naming the feature selections and example usage
(its **canary**) to build at its minimum supported Rust version (MSRV); §5.7
defines it.

The threat model includes malicious pull requests, candidate substitution,
conflicting registry versions, stale or expired artefacts, malformed reports,
unsafe workflow edits, and partial network failures. GitHub's runner and
identity service, reviewed shared tooling, and the approved source producer
remain trust assumptions. A digest binds bytes; it does not prove that an
authorized producer built honest source or that a maintainer chose a safe tag.

Maintainers need the ownership and permission view in §3. Adapter developers
need the receipt and interface contracts in §§4–5. Release operators need the
failure decisions in §6. Security and implementation reviewers need the
explicit assumptions, negative controls, and limits in §9. These views answer
different questions without introducing competing specifications.

## 3. Ownership and topology

| Owner                           | Responsibilities                                                                                                                                                                                                                      | Excluded responsibilities                                                                        |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Lading                          | Candidate schema and archives; workspace reconstruction; crate graph and order; Cargo upload metadata; complete-train survey; retained-byte upload; registry verification; strict command reports.                                    | GitHub API calls, OIDC exchange, workflow events, `GITHUB_OUTPUT`, and GitHub release promotion. |
| shared-actions                  | Verified Lading installation; receipt creation and validation; exact artefact download; reusable preparation and verification; conditional authentication; structured outputs; GitHub asset reconciliation; workflow contract checks. | Duplicating registry classification or constructing publication metadata from workspace files.   |
| shared-actions (fresh consumer) | The `fresh-consumer` action: consumer construction, resolution, build, canary execution, and its report (§5.7).                                                                                                                       | Choosing feature sets, writing canaries, or making the check required.                           |
| Consumer repository             | Allowed tags and source ancestry; required checks; protected environment; permissions; enrolled crates; consumer declarations and canaries; optional binary inventory; release notes and promotion decision.                          | Reimplementing the shared transport and report adapters for each release.                        |

_Table 3: Ownership boundary._

The graph shows the gates that must succeed before GitHub release promotion.
The registry verifier and consumer builder have separate runners and artefact
outputs; the finalizer needs both results.

```mermaid
flowchart TD
    P["Prepare candidate"] --> A["Admit receipt"]
    A --> C["Build candidate as fresh consumer"]
    C --> U["Protected publisher"]
    U --> V["Verify registry"]
    U --> S["Build registry consumer"]
    V --> E["Admit release evidence"]
    S --> E
    B["Optional binary checks"] --> E
    E --> F["Finalize GitHub release"]
```

_Figure 1: Candidate release gates and the independent verification branches._

The protected publisher includes the successful all-identical survey path; it
need not upload. Optional binary checks mean pre-promotion inventory and
validation. Netsuke's smoke against public binary URLs still runs after
promotion because those URLs do not exist beforehand. Its outcome remains
visible as a post-release check rather than a prerequisite that creates a
cycle.[^3]

| Job                                | Owner of job declaration                             | Minimum access and permitted execution                                                                                                      |
| ---------------------------------- | ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Prepare                            | Shared reusable workflow                             | `contents: read`; source checkout and Cargo allowed; no OIDC, registry token, or repository write permission.                               |
| Admit candidate / release evidence | Consumer workflow, using shared receipt validation   | Read-only artefact/source access; distinct caller jobs evaluate initial policy and final evidence. Extra check-read scope only if required. |
| Fresh consumer (candidate)         | Separate job using the shared action                 | `contents: read`; Cargo builds candidate code; no OIDC, registry token, or write permission.                                                |
| Publish                            | Consumer workflow, calling `publish-crates-io`       | Protected environment; `contents: read`, `actions: read`, `id-token: write`; trusted tooling and candidate data only.                       |
| Verify registry                    | Shared reusable workflow                             | Artefact/source metadata read access; Lading read-only verification; no source build, OIDC, or registry credential.                         |
| Consumer smoke                     | Separate job in the verification workflow            | Read access to the admitted source declaration; Cargo allowed in a fresh workspace; no OIDC, registry token, or write permission.           |
| Finalize                           | Consumer workflow, calling `finalize-crates-release` | `contents: write` and artefact read access; trusted GitHub adapter only; no OIDC or candidate execution.                                    |

_Table 4: Job permission and execution boundaries._

The caller starts with `permissions: {}` and grants each job its required
permissions. A reusable workflow cannot obtain permissions that its caller
withholds. A composite cannot declare the caller's protected environment;
setting an input named `environment` would not create that gate.[^9]

Keeping the publisher job local makes the consumer's environment, permissions,
and admission conditions reviewable together. It is a policy choice, not a
crates.io restriction on reusable workflows. GitHub's ordinary OIDC claims
describe the caller; `job_workflow_ref` identifies the reusable callee.[^10]
The inspected crates.io implementation derives the configured workflow filename
from `workflow_ref`. Enrolment therefore names the consumer workflow and its
environment, rather than substituting the shared workflow filename.[^11]

## 4. Candidate and receipt contracts

### 4.1. Candidate identity

Lading's candidate specification remains authoritative.[^1] The bundle contains
exactly `candidate.json` and the declared `archives/<name>-<version>.crate`
files. Preparation reports, producer receipts, and later observations travel
separately. shared-actions must not add GitHub-only fields or helper
executables to the bundle.

The independently supplied candidate digest hashes the exact `candidate.json`
bytes. The manifest binds each archive's digest, identity, and dependency
order; Lading separately enforces size limits. GitHub's artefact digest hashes
the transport archive; these digests serve different purposes and must never
substitute for one another.

An adapter supplies Lading's expected repository, source commit, tag, and
candidate digest from admitted workflow context and trusted producer outputs.
Reading a value from the downloaded candidate and returning it as its own
expected value provides no independent check. The adapter rejects unsupported
schema versions before invoking the corresponding command contract.

### 4.2. Producer receipt

Receipt v1 is a proposed closed JSON object. All fields below are required;
rehearsal uses a null `source_tag`. IDs use decimal strings to avoid JavaScript
integer precision loss. SHA-256 digests use `sha256:` followed by 64 lower-case
hexadecimal digits. Commit hashes use 40 lower-case hexadecimal digits.

| Fields                                                                                              | Meaning and authority                                                                                                                          |
| --------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `candidate_schema_version`                                                        | Both equal `1` for the proposed profile; readers reject unknown versions.                                                                      |
| `repository_id`, `repository`                                                                       | Numeric repository identity and owner/name from the caller's GitHub context.                                                                   |
| `source_commit`, `source_tag`, `intent`                                                             | Expected commit, optional tag, and `release` or `rehearsal`; release admission checks the peeled tag commit against caller policy.             |
| `caller_workflow_ref`, `caller_workflow_sha`                                                        | Caller workflow identity and code revision from GitHub context, checked against the approved caller.                                           |
| `shared_workflow_ref`, `shared_workflow_sha`                                                        | Shared preparation workflow repository/path at a full commit and that commit separately; compare against the caller's reviewed dependency pin. |
| `producer_run_id`, `producer_run_attempt`                                                           | Run ID and positive integer attempt captured when preparation actually uploads the candidate.                                                  |
| `candidate_artifact_id`, `candidate_artifact_name`, `candidate_artifact_digest`                     | Immutable upload result, diagnostic name `crates-candidate-<run>-<attempt>`, and transport digest. Names never select a download.              |
| `candidate_manifest_digest`                                                                         | Hash of the sealed manifest bytes, computed before upload and emitted independently of the candidate.                                          |
| `preparation_report_artifact_id`, `preparation_report_artifact_digest`, `preparation_report_digest` | Separate report artefact ID, transport digest, and hash of the raw strict report file. The report must identify this candidate.                |

_Table 5: Proposed receipt v1 field contract._

The following specimen uses invented IDs and repeated-digit hashes; it does not
identify a real run or a released shared workflow.

```json
{
  "schema_version": 1,
  "repository_id": "12345678",
  "repository": "leynos/wireframe",
  "source_commit": "1111111111111111111111111111111111111111",
  "source_tag": "v0.1.0",
  "intent": "release",
  "caller_workflow_ref": "leynos/wireframe/.github/workflows/release.yml@refs/tags/v0.1.0",
  "caller_workflow_sha": "1111111111111111111111111111111111111111",
  "shared_workflow_ref":
    "leynos/shared-actions/.github/workflows/prepare-crates-release.yml@2222222222222222222222222222222222222222",
  "shared_workflow_sha": "2222222222222222222222222222222222222222",
  "producer_run_id": "123456789",
  "producer_run_attempt": 1,
  "candidate_schema_version": 1,
  "candidate_artifact_id": "234567890",
  "candidate_artifact_name": "crates-candidate-123456789-1",
  "candidate_artifact_digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "candidate_manifest_digest": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "preparation_report_artifact_id": "345678901",
  "preparation_report_artifact_digest": "sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
  "preparation_report_digest": "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
}
```

The reader limits a receipt to 8 KiB, rejects duplicate JSON keys, unknown
fields, control characters, invalid types, and inconsistent field pairs. It
checks that the artefact name contains the recorded run and attempt and that
the shared workflow ref ends with the recorded commit. The report artefact
contains only the expected report file. Size limits for candidate manifests and
archives remain Lading's contract; the transport adapter also bounds download
and extraction before handing files to Lading.

The preparation workflow emits a compact `receipt` output and scalar
`candidate-digest`, `candidate-artifact-id`, and `candidate-schema-version`
outputs. Scalars must agree with the parsed receipt. It writes a separate
receipt artefact for inspection, but a downloaded receipt alone is not an
authority source. No output contains a token, arbitrary path, executable URL,
or shell fragment. Helpers serialize outputs through the Actions toolkit and
reject multiline scalar values.

Version 1 permits one candidate-producing job per workflow run attempt. The
fixed producer job supplies the receipt values; GitHub transports its outputs
but does not attest to their truth. Admission trusts that approved execution
and independently checks repository, run, source context, and tooling pins.

GitHub artefact metadata exposes the artefact ID, transport digest, run ID,
repository identities, and head commit; it does not expose a producer attempt
field.[^12] The adapter checks those available properties against expected
values and binds the original attempt through the trusted preparation job's
outputs. It must not describe an artefact lookup as independent proof of the
attempt or of the source's honesty.

### 4.3. Admission and reruns

Version 1 admits receipts only through the declared `needs` relationship within
the same workflow run. The consumer's read-only admission job checks the
receipt, source ancestry or equivalent source rule, required checks, successful
preparation, and the approved workflow/action pins. Release admission also
requires the approved tag-push event and a tag target matching the source
commit. Rehearsal admission instead requires the caller-approved rehearsal
source, a pull request or manual dispatch, and the admitted source commit; it
never authorizes publication. The protected publisher repeats receipt,
artefact, intent, tag, and candidate checks before exchange and refuses any
receipt whose intent is not `release`. An admission boolean never replaces
these checks.

Admission compares the receipt's run ID to the current run ID, and requires a
positive producer attempt no greater than the current attempt. A failed-job
rerun may legitimately consume an earlier successful preparation attempt. It
preserves that receipt verbatim; it neither substitutes the current attempt nor
searches for the newest matching artefact. A rerun of preparation uploads new
immutable IDs and emits a new receipt, which requires new admission.

The adapter downloads by exact ID, refuses expiry or missing metadata, requires
transport-digest mismatch to fail, validates extraction paths and inventories,
and compares the manifest digest. Lading's subsequent `candidate survey`
performs semantic candidate validation before registry observation; the design
does not assume an additional public offline-validation command or import a
private Python loader. Any inconsistency stops the path before authentication.
Rebuilding an expired candidate creates a new identity and needs a new
admission decision. Detached receipts, cross-run discovery, and `workflow_run`
promotion are outside this profile.

## 5. Shared component contracts

All names below describe proposed components. New actions belong under
`.github/actions/<name>/`, with their metadata, documentation, tests, and
changelog together. Reusable workflows belong under `.github/workflows/`.
Composite actions coordinate steps; bundled TypeScript helpers implement
non-trivial GitHub I/O and receipt/report translation, following repository
guidance.[^6] Lading retains the candidate and registry domain model.

Workflow inputs and action outputs form an explicit versioned adapter contract.
Report field selectors must come from the ratified Lading schema; examples or
human-readable summaries cannot become an accidental parser API. The installer
and new action helpers resolve through their pinned `github.action_path`, or an
independently pinned tooling checkout. A candidate receipt never selects the
executable source revision.

### 5.1. `install-lading`

The composite accepts an exact supported `version` and an approved installation
profile. It returns an absolute `lading-path` and the verified distribution
lock digest. The publisher uses its own reviewed profile; candidate data cannot
override the version, interpreter, package source, or executable path.

The initial Python distribution profile records the Lading wheel, every
transitive wheel, Python runtime build, target platform, and trusted digests.
The action verifies downloads against this reviewed lock, creates a private
environment, and installs only those wheels without dependency resolution or
source builds. The interpreter and installer bootstrap also need immutable
sources and integrity checks. A hashed top-level wheel with floating
dependencies does not satisfy R2 or R6.

The publisher uses a fresh tool directory and never restores or populates a
shared mutable executable cache. Other jobs may cache only if they revalidate
the complete environment before execution. A successful `--version` probe is a
smoke check, not a substitute for this validation. `install-tool` provides a
manifest-driven precedent, while `install-makeutil` provides an independent
cached-executable hash check; neither currently installs the required Lading
contract.[^2]

The installed entry point runs from a controlled directory with isolated Python
imports, no inherited project configuration, and a bounded environment. The
implementation must prove that the generated launcher preserves those
properties before returning its executable path. Unsupported targets, missing
wheels, mismatched hashes, or unavailable runtime downloads fail; the action
does not fall back to source installation, an older Lading, or `latest`.

### 5.2. `prepare-crates-release.yml`

The reusable workflow accepts the expected repository and source commit,
workspace path, `intent` defaulting to `rehearsal`, release tag when
applicable, Rust toolchain, and an approved preparation profile. The caller's
reviewed workflow supplies those values. Preparation may execute candidate
code, so it receives no OIDC authority, registry credential, or inherited
secrets.

The workflow checks out the exact selected commit with persisted credentials
disabled, installs the approved tools, and invokes `lading candidate prepare`.
Lading owns workspace discovery, temporary reconstruction, graph validation,
packaging, and sealing. The workflow does not introduce another Git workspace
copier or a second dependency-order algorithm. `setup-rust` and preliminary
Cargo-version checks may remain in this unprivileged job.

Preparation requires a complete successful strict report for the expected
source and candidate. It computes the manifest digest, uploads the exact
candidate inventory with overwrite disabled, retains the report separately, and
constructs §4.2's receipt from the returned artefact IDs and its actual
context. Output publication happens last. A missing report or failed upload
cannot leave an admissible success output.

The shared read-only adapter also supports admission and rehearsal survey. It
translates Lading's structured decision and retains diagnostics; it does not
infer permission from exit status alone. A rehearsal may legitimately report an
existing conflicting version. That observation must remain a refusal for
publication, even when the survey itself completed successfully.

### 5.3. `publish-crates-io`

The composite accepts `receipt`, independent expected repository/commit/tag
values, and a bounded publication policy from the caller. It returns `result`,
`candidate-digest`, and an immutable publication-evidence receipt. The
successful `result` values are `published` and `identical`. Refusal, partial
progress, or failure records diagnostics and fails the action; missing outputs
never imply success.

The consumer-owned job declares the protected environment and OIDC permission.
The composite performs these ordered operations:

1. Install the pinned tool in isolation, validate the receipt against current
   context and approved pins, and download the exact candidate and preparation
   report. Require their complete, matching evidence.
2. Invoke `lading candidate survey` with independent expected identity and
   digest. Require the ratified report schema and a complete structured
   decision. Lading must validate the complete upload metadata before exchange;
   that behaviour specifically depends on Lading 6.3.1.
3. For `refuse`, fail without authentication. For an all-identical `skip`,
   emit `identical` with the survey evidence and perform no token exchange.
4. For `publish`, invoke a full-SHA-pinned
   `rust-lang/crates-io-auth-action` and pass its token only to the subsequent
   Lading invocation as `CARGO_REGISTRY_TOKEN`.
5. Invoke `lading candidate publish --live`, supplying the same expected
   identity and digest and a remaining-time deadline. Lading revalidates,
   resurveying before writes, snapshots retained bytes, and owns all upload and
   reconciliation decisions. Retain its strict report before emitting success.

The official authentication action masks its token, exposes it as an output,
and registers post-job revocation.[^13] The composite must preserve that
cleanup path, avoid copying the token into job outputs or reports, and never
install a stored-token fallback. Failed revocation cannot undo a publication;
the token also has the service's bounded expiry.

The supported caller shape lets the publisher job complete successfully for both
`published` and `identical`. Only the authentication and upload steps skip on
the latter path. This removes ambiguity between an intentional no-upload result
and a skipped job. The verifier rejects a skipped, cancelled, or failed
publisher job in this profile. Adopters must update older skipped-job wiring.

The whole job has OIDC capability, including installation and preflight. Moving
authentication later does not make earlier candidate code safe. The job must
contain no consumer checkout, Cargo invocation, Make target, source-based
helper, package build, caller-provided shell callback, or credential provider.

### 5.4. `verify-crates-release.yml`

The workflow accepts the same candidate receipt and independent expected
identity, and the successful publisher result/evidence. It returns distinct
registry and consumer evidence receipts, plus a combined success result only
after both jobs complete successfully.

The registry job revalidates the handoff and invokes `lading candidate verify`
without a registry credential. It independently observes each public archive,
index checksum, readiness, and yank state. A publication report cannot replace
these observations. Its report uses an immutable artefact ID and binds to the
candidate digest, expected source, verifier job/run/attempt, and supported
report schema.

The consumer job uses a different runner and no writable storage shared with
the verifier. It runs the fresh-consumer check (§5.7) with `source: registry`,
for the exact released versions, at the admitted source commit's declaration.
It applies no `[patch]`, registry replacement, retained lockfile, or restored
build cache. Cargo generates a fresh lockfile, which the report retains as
evidence.

Consumer code may execute here because this job has no publishing authority.
Its result demonstrates the declared usage and configuration, not the absence
of all defects in the crate. The verifier's report remains available even if
this build fails.

### 5.5. `finalize-crates-release`

The consumer decides whether and when to promote a GitHub release. A dedicated
read-only admission job checks producer, publisher, verifier, and consumer
evidence; the write-capable finalizer repeats the identity and evidence checks
itself. It accepts exact evidence receipts, the expected tag/commit, release
notes, and a declared asset inventory. Library callers need no binary assets.

Every evidence receipt names its kind and schema, candidate digest, source,
producer job/run/attempt, immutable artefact ID, transport digest, and report
digest. The finalizer accepts only outputs from the approved jobs and checks
their GitHub conclusions as well as their complete strict reports. In
particular, a success-shaped JSON file cannot compensate for a failed job.

Evidence identifies its producer by numeric GitHub job ID, or by a unique
approved job key within the recorded run attempt. The reader queries that
attempt explicitly and refuses ambiguous matches; the default latest-attempt
job listing cannot validate a reused earlier producer. Preparation uses the
single producer job fixed by the approved profile (§4.2).

Registry verification must come from the finalizer's current run attempt.
Candidate and publisher evidence may come from earlier successful attempts;
consumer evidence may do so only for the identical candidate, source, and
consumer declaration. GitHub preserves outputs from jobs omitted from a partial
rerun.[^12] Rerunning a failed finalizer alone therefore refuses stale registry
evidence. The operator reruns the registry-verification job and its dependent
admission and finalization jobs. A full workflow rerun also works, but creates
a new candidate receipt and requires new admission. Hosted qualification must
cover these exact dependency edges and output-retention semantics.

Every GitHub release requires a `crates-release-identity.json` asset, even when
its optional or binary asset inventory is empty. Its closed v1 object contains
`schema_version`, `repository_id`, `repository`, `source_commit`, `source_tag`,
`candidate_schema_version`, and `candidate_manifest_digest`, using §4.2's types
and non-null release tag. The adapter serializes sorted keys, compact JSON, and
one trailing newline. It includes no attempt, timestamp, or observation report,
so retries of the same candidate produce identical bytes.

The expected inventory always includes this identity asset. The adapter derives
it from independently admitted values and compares the existing asset before
accepting a public release. The same tag and commit with a different candidate
digest must fail. A public release without this binding needs an explicit
migration decision; v1 does not adopt it automatically.

The adapter first resolves the tag to the admitted commit and lists the exact
existing release inventory. It creates a draft whose body is the canonical
identity bytes defined above, so the candidate binding exists before any asset
upload. On resume, it accepts a draft whose body is either those exact bytes or
the caller's release notes paired with a byte-identical
`crates-release-identity.json` asset; a draft with neither binding is refused
before it receives any asset. This preserves recovery for an interrupted
attempt with the same candidate while preventing a different candidate digest
for the same tag and commit from attaching its identity to another candidate's
draft. It uploads missing declared assets, accepts byte-identical existing
assets, refuses conflicts, unexpected assets, or an unexpected public release,
and replaces the identity body with the caller's release notes only after the
identity asset is present and verified. It checks the completed inventory and
resolves the tag again immediately before promotion. After the write, including
an ambiguous response, it reads back the same release ID, public state, tag
target, identity asset, and inventory before reporting success. A public
release is an idempotent success only when its tag, candidate identity, and
complete required inventory match.

Candidate retention and evidence use explicit filenames and digests; the
adapter never discovers assets through a broad glob and never uses `--clobber`.
Optional binary inventory comes from the caller's approved build evidence for
the same source commit. Netsuke's generic reconcile/compare mechanisms inform
this adapter, while its binary policy remains local.[^3]

A GitHub failure after registry publication leaves a partial release. The next
attempt verifies the same candidate's registry state and resumes GitHub
reconciliation. It does not rebuild crates or interpret finalization failure as
permission to republish them. The caller serializes finalization for the same
tag and restricts independent writers; the finalizer still compares state after
concurrent-create responses rather than overwriting it.

### 5.6. `crates-release-contracts`

A separate package under `packages/crates-release-contracts/` checks consumer
workflow files against this profile. It follows the existing `cv005-contracts`
distribution and fixture pattern without adding crates.io policy to the
CodeScene-specific package.[^14] Its command accepts the repository root and a
closed caller policy, reports precise violations, and fails on unreadable or
unsupported declarations.

The checker follows relevant local reusable workflows and composite actions,
accounts for job permission overrides, and validates approved external pins. It
rejects PR-reachable publication, unsafe trigger paths, missing protected
environments, OIDC in build jobs, candidate execution anywhere in the
publisher, unbound artefacts, mutable tooling references, unguarded
finalization, and per-tag publication groups that permit concurrent crate
trains.

The checker recognizes a deliberately bounded workflow profile. It fails closed
on dynamic expressions or external action contracts it cannot resolve; it does
not claim to prove arbitrary GitHub Actions programs safe. Versioned positive
and negative fixtures include the revised Wireframe and Netsuke callers and the
same-run rerun cases. Remote environment protection, branch/tag rules, and
per-crate enrolment remain operational evidence that static YAML analysis
cannot establish.

### 5.7. `fresh-consumer`

A library's lockfile and resolver setting do not reach its consumers. A
repository can therefore pass its minimum-version job while a new downstream
workspace resolves a dependency that needs a newer compiler.
[pgtestkit 0.9.0](https://github.com/leynos/pg-embed-setup-unpriv/issues/523)
declares Rust 1.94, yet a resolver-2 consumer resolves `smallvec 2.0.0-rc.2`,
which needs Rust 1.100. This design adds a second path beside the locked
development build, and neither replaces the other
([shared-actions #777](https://github.com/leynos/shared-actions/issues/777)).

The action lives at `.github/actions/fresh-consumer`. Estate policy credits the
check only to that full path, so no input may weaken it: there is no input for
the toolchain, resolver, incompatible-version policy, feature selection, or
canary. A failure is never repaired by pinning the library's lockfile, changing
the consumer's resolver, or raising the declared version without an explicit
owner decision. This check needs nothing from Lading and can ship before it.

#### 5.7.1. One implementation, two callers

The `source` input selects where the packages come from. Everything after that
is one code path.

- `workspace`: ordinary CI and the weekly run. The action packages the
  checkout's publishable libraries with a Cargo release that the action pins.
- `candidate`: release admission before upload. The action takes the exact
  `.crate` files offered for publication and records each SHA-256 digest.
- `registry`: after upload and in the weekly run. The action resolves exact
  published versions from crates.io with no substitution.

The other inputs locate things:

| Input                 | Meaning                                             |
| --------------------- | --------------------------------------------------- |
| `source`              | `workspace` (default), `candidate`, or `registry`.  |
| `manifest-path`       | Workspace manifest, for `workspace` and `registry`. |
| `candidate-directory` | Directory of `.crate` files, for `candidate`.       |
| `packages`            | For `registry`, `name` or `name@version` entries.   |
| `report-path`         | Where to write the JSON report.                     |

The outputs are `report-path` and `verdict`. Release admission is a second
action, `.github/actions/fresh-consumer-admit`, with the required inputs
`report-path` and `candidate-directory`, so that no input turns a check into a
verification of an earlier one.

#### 5.7.2. Declaration

Each library declares its check in its own manifest, so that the declaration
travels in the packaged, normalized manifest. Cargo 1.83.0 and 1.94.0 both
preserve this table (observed 22 December 2026).

```toml
[package.metadata.df12.consumer]
canary = "consumer/canary.rs"
run = true
no-default-features = true
dependencies = { clap = { version = "4", features = ["derive"] } }
siblings = ["example-macros"]
internal-features = [{ name = "loom-tests", reason = "test-only model checking" }]

[[package.metadata.df12.consumer.feature-sets]]
name = "diesel"
features = ["diesel-support"]
```

- `canary` is a single Rust program with a `main` function that uses the
  library's public API. It is read from the packaged archive, so it must be in
  the package and always matches the version under test. A feature set may name
  its own canary.
- The canary is always built. It is run unless `run = false`, which suits
  usage that needs a service the runner lacks.
- Default features are always checked, and nothing turns that off.
  `no-default-features` is required: `true` adds a build without default
  features. Each feature set adds another build.
- `dependencies` lists what the canary itself needs from crates.io. Path, Git,
  alternative-registry, and release-set dependencies are refused.
- `siblings` names other published packages of the same workspace that a real
  consumer depends on directly, such as a macro crate. The action supplies the
  version: the candidate archive in CI and at release, and the matching
  published version in registry mode.
- Every feature that enables an optional dependency, and every feature that
  holds `dep/feature` or `dep?/feature`, must be in the default set, in a
  declared feature set, or in `internal-features` with a non-empty reason. A
  feature reached through a checked feature or the default set counts as
  checked. `dependency/feature` counts as turning the feature `dependency` on
  only when `dependency` has an optional declaration that is not limited to a
  platform, because Cargo skips a declaration for another platform. A
  dependency's feature can bring in optional dependencies that the library's
  own manifest does not show. An empty reason fails. The report lists every
  exclusion. A feature cannot be both internal and in a feature set.
- Unknown keys fail, so a misspelt key cannot narrow the check. The report
  states every `run = false` and `no-default-features = false`.

A library is a package with a library or procedural-macro target that does not
set `publish = false` or `publish = []`. A `publish` list of registries counts
as public, as an unset `publish` does. A public library with no table is a
warning in ordinary CI and the weekly run, and a failure when that package is
itself being released. A declared library with no `rust-version` always fails;
the action does not guess a floor.

The `registry` source and the weekly registry run look a version up on
crates.io only when the package's `publish` setting permits crates.io: unset,
or a list that names `crates-io`. A public library whose list excludes
crates.io is reported as not checked there, because a crate of the same name on
crates.io would be someone else's. A caller that names versions in `packages`
chooses them itself.

#### 5.7.3. Archives and substitution

For `workspace` and `candidate` sources, the action unpacks the archives
outside every workspace, commits them to a temporary Git repository, and
generates one `[patch.crates-io]` entry for each release-set crate. This is the
only substitution. Crates released together then resolve to each other's
candidates, because Cargo has already rewritten their path dependencies into
version requirements.

A Git substitution matters. Cargo treats a path patch as local code and applies
the crate's own lint levels to it, so a candidate can fail for a lint that no
registry consumer would see. A Git dependency has its lints capped, as a
registry dependency does (observed with Cargo 1.94.0).

The action then checks the resolved graph, because Cargo only warns about an
unused patch:

- the package under check, and every other release-set package in the graph,
  comes from the temporary repository;
- the consumer's direct requirement is the exact candidate version;
- every other non-local package comes from crates.io; and
- the consumer contains no other `[patch]`, `[replace]`, or `[source]` entry.

The report lists each substituted package with its version and archive digest.

#### 5.7.4. Consumer, Cargo, and toolchain

For each package and feature selection, the action creates a new workspace
outside the repository, with no lockfile, an explicit `resolver = "2"`, and
`resolver.incompatible-rust-versions = "allow"`. It runs Cargo from that
directory, with its own `CARGO_HOME` and without inherited `CARGO_*`,
`RUSTFLAGS`, compiler overrides, wrappers, or toolchain overrides.

The exact `rust-version` in the packaged manifest selects the toolchain, and
that toolchain's Cargo both resolves and builds. Cargo before 1.84 warns that
it ignores the resolver setting and behaves as `allow`, which is what its users
get. Cargo 1.84 and later honour the setting. An older Cargo that cannot read a
manifest or index entry is a real consumer failure and is reported as one. The
consumer rejects a canary that never names the library. Cargo before 1.100
leaves this to the `unused_crate_dependencies` compiler lint, denied on the
canary alone. Cargo 1.100 silences that lint and reports unused dependencies
itself, so the consumer manifest also denies `unused_dependencies` under
`[lints.cargo]`, and the build selects no target, which would switch Cargo's
lint off (observed with Cargo 1.100.1). Neither lint can judge whether the use
is meaningful; review does that.

A resolver-3 control is resolved and reported for every check. It is the same
consumer with `resolver = "3"` and
`resolver.incompatible-rust-versions = "fallback"` in place of `allow`. It is
built only when resolver 2 fails, to show whether the floor itself or the
unconstrained graph is at fault. A floor older than 1.84 needs a newer Cargo to
resolve the control; the floor toolchain still builds it. The control never
changes the verdict.

#### 5.7.5. Report and evidence

The action writes a JSON report and a job summary. For each selection it
records the toolchain, features, resolved packages, substitutions, exclusions,
control result, and verdict. A failure names the offending crate, the Rust
version that crate declares, and its dependency path, or states that it
declares none.

Release admission binds the report to the package, version, archive digest,
feature selections, and toolchain. The report also lists every archive offered,
binary-only packages included, and admission rejects a directory whose archives
differ from that list. A report that differs in any of them is rejected. A
missing or failed result blocks upload even when the locked build passes.

The publisher also requires each archive digest in the admitted report to equal
the digest that the admitted candidate manifest records for that archive, where
that manifest matches the receipt's candidate digest (§4). A report for other
bytes rejects the upload, on the retained-archive path as on any other.

Until a retained-archive publisher uploads the checked bytes, the release job
packages again immediately before upload, compares each SHA-256 digest with the
checked one, and refuses to publish on a mismatch. Repeated packaging of the
same source gave identical bytes locally, with one toolchain and directory and
no version-control information. **This is unproven in CI until the pilot.**

#### 5.7.6. When and where it runs

Concordat credits the check under its `rust-consumer-compatibility` rules,
FC-001 to FC-003: declaration, pull-request and weekly wiring, and release
admission.

- Every pull request. The action filters changes itself, so callers put no
  `if:` on the step or job, and the job always reports and can later be
  required. It skips the check only when it can tell that no manifest, feature,
  toolchain file, Cargo configuration, packaging input, canary, or workflow
  changed. When it cannot determine the change set, it runs the full check.
  Release and weekly runs never skip.
- Every release, before upload and again against the registry.
- Weekly, for the packaged default branch and for the latest published version
  of each declared library. A published version with no declaration or no
  `rust-version` is reported as unchecked or failing respectively.

A scheduled failure is tracked in one issue per repository, through the
`report-scheduled-failure` action with a lane of its own. The first failure
opens the issue and each later one adds a comment. A maintainer closes it once
the cause is fixed, and a failure after that opens a new issue. The reporter is
a separate job with `issues: write`. This replaces an earlier plan to stay
silent on an unchanged failure and to close the issue on recovery, so that
every scheduled check in the estate reports in the same way
([shared-actions #775](https://github.com/leynos/shared-actions/issues/775)).

The check runs on a free GitHub-hosted runner, in its own small job with
`contents: read`. It is never part of the full CI or coverage jobs. An estimate
of three to eight minutes covers one crate with two feature selections; the
pilot measures it. No repository makes this check required without its owner's
agreement, and none before 4 January 2027.

The locked minimum-version build is the other path, for which
[shared-actions #622](https://github.com/leynos/shared-actions/pull/622)
proposes the `msrv-check` action. Neither action counts as the other. A
consumer build that uses the minimum-version-aware resolver, such as an edition
2024 fixture that declares `rust-version`, does not satisfy this section.

## 6. Lifecycle and failure handling

| Observation or failure                                                             | Required next action                                                                                                                             |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Rehearsal candidate                                                                | Retain and report preparation/survey evidence; never enter the publisher or finalizer.                                                           |
| Fresh-consumer check missing or failed for the candidate                           | Refuse upload. Correct the published constraints or ask the owner; never pin the library's lockfile.                                             |
| Entire release set absent, or a verified mixture of absent and identical versions  | Complete metadata validation, authenticate once, and let Lading publish absent crates in dependency order.                                       |
| Entire release set identical and not yanked                                        | Return successful `identical` without exchange; still require independent verification and consumer smoke.                                       |
| Conflict, yank, indeterminate evidence, or incomplete report anywhere in the train | Refuse before exchange and before any new write. A successful survey process alone does not override refusal.                                    |
| New crate name without existing enrolment                                          | Report bootstrap/enrolment failure; require the separate maintainer process.                                                                     |
| Lost upload response, propagation delay, or token expiry                           | Preserve partial evidence; let Lading reconcile within its deadline. Stop on unresolved state; no blind upload retry or automatic token refresh. |
| Failed downstream job on a later attempt                                           | Preserve the successful producer receipt; fetch exact IDs and resurvey current registry state.                                                   |
| Missing/expired candidate or substituted evidence                                  | Fail closed. New preparation requires a new receipt and admission.                                                                               |
| Cancelled job or failed report write                                               | Emit no success claim. A later run derives registry state afresh, even if the previous report never reached storage.                             |
| Registry complete but GitHub finalization incomplete                               | Reverify, then reconcile the same GitHub inventory without rebuilding or replacing assets.                                                       |

_Table 6: Lifecycle decisions; Lading owns the registry state machine._

crates.io issues a 30-minute trusted-publishing token in the inspected
implementation.[^11] The publisher job has a 25-minute ceiling; each invocation
receives the smaller of Lading's command limit and the job's remaining budget,
with time reserved for reports and cleanup. Publication never exceeds Lading's
1,200-second session ceiling. Exhausting the budget stops the train and records
partial progress; per-crate retries cannot extend the session.

Finalization requires successful preparation and admission, a successful
publisher result in the allowed set, successful independent registry
verification, and successful required consumer checks. The implementation must
encode that complete predicate. `always()` alone, a non-failure status, an
arbitrary skipped job, or a publication report without verification cannot
authorize a write.

## 7. Security and policy

The caller permits release publication only from approved tag pushes in its own
repository, then rechecks the tag/commit and source policy. Pull requests and
manual dispatches use the rehearsal path in v1. GitHub reruns retain the
original event, while the receipt preserves the actual producer attempt. The
supported profile excludes `pull_request_target` and `workflow_run`; crates.io
also rejects these two event types in the inspected exchange
implementation.[^11]

Each release-set crate must already exist and have its own matching Trusted
Publisher registration. The crate owner enrols the consumer repository,
workflow, and protected environment. First publication of a new crate requires
a separate bootstrap procedure; the composite never substitutes a stored API
token when enrolment fails.[^11] Consumer maintainers must verify environment
reviewers, tag rules, and required-check policy before production adoption.

Use full commit pins for shared and third-party actions and immutable reviewed
tool profiles. The publisher executes helpers from the trusted action package,
not from the consumer checkout or downloaded bundle. It accepts no registry
override, executable URL, credential-refresh command, or arbitrary additional
step. The finalizer follows the same source rule because it has repository
write authority.

One repository-wide concurrency group serializes crates.io publication across
tags and applicable workflows. It uses `cancel-in-progress: false`; GitHub.com
supports `queue: max` for up to 100 pending jobs or runs. Overflow cancels
additional arrivals, and ordering follows arrival at the group, not semantic
versions.[^15] A per-tag group cannot serialize two releases of the same crate
set. Serialization also does not control publishers in other repositories, so
Lading's fresh observations and conflict handling remain necessary.

The adapter treats all downloaded JSON, names, paths, and archives as data. It
rejects traversal, symlinks, duplicate or unexpected entries, and expansion
beyond declared limits before a privileged reader uses the files. HTTP clients
scope credentials to the intended host; redirects and logged errors must not
forward tokens or reveal signed download URLs. Report uploads use fixed
inventories outside the candidate directory and never include the tool
environment, runner home, or raw environment dumps.

## 8. Dependencies and actionable gaps

Every gap below has disposition **proposed work**. The inspected shared-actions
tree lacks the candidate-specific components; existing general helpers are
reuse precedents, not completed implementations. Lading's linked tasks are also
proposed. Each provider must demonstrate the named capability before its
consumer can pass acceptance.

| Gap                                                                | Target and resolution owner                                                                                              | Local delivery and upstream unblock condition                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | Obligation             |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------- |
| G1: Unsettled cross-project contract                               | Lading and shared-actions maintainers agree ownership, schemas, and the supported profile.                               | Local 1.1.1–1.1.2 consume [Lading 6.1.1](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#61-prepare-a-portable-candidate-with-explicit-provenance); final caller fixtures arrive through 6.6.1 at release qualification.                                                                                                                                                                                                                                                                                                                                     | R1, R5, R6; V1, V5, V6 |
| G2: No candidate-capable locked installer                          | shared-actions supplies a verified runtime/wheel profile and isolated launcher.                                          | Local 1.2.1–1.2.2 can develop against fixtures; production task 2.4.4 requires the actual distribution from [Lading 6.5.2](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#65-ship-an-installable-candidate-contract-alongside-the-existing-command).                                                                                                                                                                                                                                                                                                        | R2, R6; V2, V6         |
| G3: No immutable preparation handoff                               | shared-actions retains candidates and reports, emits receipts, and validates GitHub provenance.                          | Local 1.3.1–1.4.2 consume [Lading 6.1.5 and 6.1.2](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#61-prepare-a-portable-candidate-with-explicit-provenance). Preparation reaches source reconstruction through 6.1.3 and its 5.2.2 dependency.                                                                                                                                                                                                                                                                                                              | R1; V1                 |
| G4: No source-free publisher or complete survey adapter            | shared-actions gates exchange and invokes Lading; Lading supplies semantics and recovery.                                | Local 1.4.3 requires [Lading 6.2.3–6.2.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#62-survey-and-verify-candidates-without-release-credentials). Local 2.1.1–2.1.2 require [6.3.1 and 6.3.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#63-publish-one-retained-archive-without-executing-candidate-code); 2.1.3 requires [6.4.3–6.4.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#64-resume-an-ordered-release-train-after-partial-failure). | R1–R3; V1–V3           |
| G5: No isolated verification handoff                               | shared-actions runs independent registry verification and consumer smoke; consumers own their declarations and canaries. | Local 2.2.1–2.2.3 consume [Lading 6.2.3–6.2.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#62-survey-and-verify-candidates-without-release-credentials) and the local publisher result contract.                                                                                                                                                                                                                                                                                                                                                         | R4, R5; V4, V5         |
| G6: Existing asset uploader has different reconciliation semantics | shared-actions supplies exact-inventory finalization under consumer authority.                                           | Local 2.3.1–2.3.3 require local 2.2.3's complete evidence, transitively depending on Lading's strict report/verify capabilities.                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | R4; V4                 |
| G7: No qualified estate-wide release profile                       | shared-actions provides static contracts, hosted qualification, and release guidance.                                    | Local 1.4.4 qualifies rehearsal; 2.4.1 extends the contracts. Local 2.4.2 requires [Lading 6.4.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#64-resume-an-ordered-release-train-after-partial-failure); release qualification 2.4.4 requires 6.5.2 and [6.6.1](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#66-adopt-the-contract-through-shared-github-orchestration).                                                                                                                               | R2, R5, R6; V2, V5, V6 |
| G8: Callers still use local crate infrastructure                   | Wireframe and Netsuke maintainers migrate their respective release lanes.                                                | Local 2.5.1 requires qualified shared release 2.4.4; 2.5.2 follows Wireframe. Completion supplies [Lading 6.6.3 and 6.6.4](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#66-adopt-the-contract-through-shared-github-orchestration).                                                                                                                                                                                                                                                                                                                       | R5, R6; V5, V6         |
| G9: Nothing resolves as a fresh consumer does                      | shared-actions supplies `fresh-consumer`; libraries declare tables and canaries.                                         | Local 1.5.1–1.5.4 need no Lading capability. Release admission with retained bytes additionally needs the publisher tasks in 2.1, and task 2.1.4 binds it.                                                                                                                                                                                                                                                                                                                                                                                                                                                  | R7; V7                 |

_Table 7: Gaps, owners, dependency scopes, and acceptance links._

The [roadmap](crates-io-trusted-publishing-roadmap.md) expands these rows into
review-sized tasks. Draft contracts, fixtures, and adapters can proceed before
an upstream release; production qualification cannot. Lading 6.6.1 itself
requires 6.5.2. Local 2.4.4 consumes both and records the resulting
implementation pins and schema support. An older installable beta without
candidate commands does not satisfy that gate.

Lading 6.6.2 tracks the same shared wrapper implementation. Local completion
supplies its evidence; making local implementation require 6.6.2 would create a
dependency cycle. The Wireframe and Netsuke tasks likewise supply the 6.6.3 and
6.6.4 completion records. They are coordination mirrors, not additional
upstream implementations to wait for. No shared task needs all of Lading phase
5 merely because safe preparation depends on one of its command-boundary tasks.

## 9. Verification obligations

The obligations below remain **planned and unexecuted** for the proposed
infrastructure. Validating this document's Markdown, diagram, and specimen
contracts establishes document consistency only. It does not discharge these
runtime obligations or approve the architecture.

| ID and property                                                       | Method and discharge condition                                                                                                                                                                                                                                                               | Witness, negative control, and limits                                                                                                                                                                                                                                                                                               |
| --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| V1: R1 admits only the selected producer's exact candidate.           | Exercise the same pure receipt validator used by the adapter with generated field mutations and a hosted upload/download/rerun fixture. Every mismatch must produce zero exchange and upload calls. Record IDs, digests, and producer context in retained evidence.                          | Include a successful original-attempt receipt consumed by a later attempt. Substitute repository, commit, workflow, attempt, ID, digest, report, and expiry independently. Hosted evidence establishes native output/artefact behaviour; it does not prove producer honesty.                                                        |
| V2: R2 executes no candidate code with publishing capability.         | Run the installed publisher on a runner without Cargo, Git checkout, or project dependencies. Sentinel build scripts, hooks, and provider commands must never execute. Inspect effective permissions and pinned executable sources across the complete job, including installer and cleanup. | A valid fixture must publish through the synthetic transport. Seed an unsafe local-helper step and require the workflow checker to reject it. This assumes the pinned runtime, shared code, and runner remain trustworthy.                                                                                                          |
| V3: R3 never turns ambiguous publication into permission to continue. | Compose the adapter's real result-transition function with Lading's recovery fixtures. Explore fresh, partial, identical, conflicting, yanked, and indeterminate trains; require fresh reconciliation after a lost response and bound total session time.                                    | Cover up to three crates, two producer attempts, and two downstream attempts, with cancellation before and after each effect/report boundary. Include dependency-ready success and a lost-response negative control. These finite bounds expose short counterexamples; they do not prove service availability or all train lengths. |
| V4: R4 promotes only matching, complete independent evidence.         | Enumerate job conclusions and report states through the actual finalization predicate. Exercise GitHub create/upload/retry boundaries, verifying that missing assets resume and mismatched assets never overwrite.                                                                           | Include successful `published` and `identical` paths; seed a stale tag, failed smoke, truncated report, wrong candidate at the same commit, old-attempt registry evidence, and skipped publisher. Confirm consumer-job writes cannot alter the verifier artefact. Remote changes after the final check remain an external race.     |
| V5: R5 supports distinct library and application policies.            | Run positive caller fixtures for Wireframe and Netsuke through the workflow checker and hosted rehearsal path. Reject permission, trigger, environment, pin, and finalization mutations while allowing optional binary gates.                                                                | A library fixture succeeds with no binary inventory. The application fixture retains pre-promotion binary checks and post-promotion public-URL smoke. Static fixtures cannot demonstrate the actual remote environment or crate-owner settings.                                                                                     |
| V6: R6 qualifies the exact installed tool and action contract.        | Install the reviewed distribution on a clean qualified target, run candidate/report compatibility fixtures, and retain runtime/wheel/action digests and hosted qualification results. Action release acceptance requires the actual Lading 6.5.2 distribution and 6.6.1 caller fixtures.     | An old candidate-incapable beta, missing wheel, tampered cache, changed launcher, or unknown schema must fail. Qualification covers the recorded target and tool versions only; pin or upstream contract changes invalidate the affected evidence.                                                                                  |
| V7: R7 finds a floor violation that a resolver-2 consumer would meet. | Run the action against a synthetic registry whose newest dependency version needs a newer compiler than the candidate declares. Require failure that names that dependency, and success once the candidate's constraint excludes it.                                                         | The resolver-3 control passes on the failing case. Seed an unused patch, a missing sibling, an undeclared optional feature, an empty exclusion reason, and a mismatched digest. Only the tests may replace the registry. The live registry can still differ tomorrow; the weekly run bounds that.                                   |

_Table 8: Verification methods, non-vacuity checks, and evidence limits._

Generated cases must reach each material partition; an empty generator, skipped
assertion, or expected-failure marker cannot discharge an obligation. The
transition model should call the adapter's policy function rather than restate
its logic in a separate toy implementation. Lading's tests own exact upload
bytes, Cargo metadata conformance, and registry graph semantics; shared tests
exercise the integration and must not replace those guarantees with mocks that
assume the disputed result.

Use pairwise coverage for ordinary profile/toolchain/runner combinations, plus
explicit high-risk sequences for changed producer attempts, two simultaneous
tags, all-identical results, lost upload responses, interrupted evidence
uploads, token expiry, and finalizer retries. A hosted GitHub qualification
lane must establish the semantics that local workflow emulation cannot:
permissions, environment gates, immutable artefact IDs, and partial reruns. Its
ordinary tests use synthetic registry writes and controlled fixtures.

GitHub identity, job output delivery, artefact immutability, environment
enforcement, and crates.io's token and registry interfaces are external axioms.
Record the versions and documentation relied upon, and test repository-owned
configuration against the real boundaries where feasible. A normally authorized
adopter release later supplies operational evidence for actual enrolment, token
exchange, propagation, and consumer use. A simulated exchange cannot certify
those deployment settings.

## 10. Compatibility and adoption

The new actions and receipt format have no released consumers or persisted
production receipts. Their implementation should change together with their
fixtures and caller examples; it needs no compatibility aliases, private-API
shims, or parallel old/new publisher implementation. During proposal review,
field names may change through G1. Once deployed, receipt wire versions and
retained records need explicit reader support or a deliberate fail-closed
cutover. That data-format obligation does not justify source-API wrappers.

Existing released actions keep their own contracts. The new publisher and
finalizer do not silently change `determine-release-modes`, binary staging, or
`upload-release-assets`. Shared actions follow repository release conventions,
record their Lading profile and accepted schema versions, and give consumers
full commit pins. Pin updates repeat affected V1–V6 qualification rather than
treating a matching version string as evidence.

Wireframe adopts first. Its migration replaces name-based overwritable
retention, privileged rebuilding, human-summary parsing, and clobbering
finalization. It preserves crate selection, source ancestry policy, and its
registry MSRV smoke. Netsuke then adopts the same crate path while retaining
its platform builds, downstream canaries, binary inventory policy, and public
delivery checks. Neither migration makes binary inputs mandatory for a
library.[^3][^4]

Alternative registries, automatic first-crate bootstrap, cross-repository
release transactions, detached cross-run admission, signing/attestations, and
generalized binary packaging remain outside this programme. Extending any of
those boundaries requires a separate design change; this roadmap schedules no
speculative extension work.

The proposal is ready for review and bounded contract/fixture planning.
Implementation acceptance remains blocked by the explicit upstream capabilities
and qualification gates in §8. Maintainers must settle the exact Lading report
selectors, supported Cargo/runtime baseline, installation lock, protected
environment policy, and caller fixtures before claiming the corresponding
production contract.

At the inspected documentation-skills revision, neither the available skill
catalogue nor the repository bundle exposed an `execplans` skill and template.
No execution plan or implementation approval is implied by this design. A
receiving implementation plan must carry the selected R/G/V identifiers,
conformance revisions, target state, dependency unblock conditions, external
axioms, and acceptance evidence. Changes to Lading PR #439, tool pins, GitHub
or crates.io contracts, or either caller's release graph require impact
analysis in both the design and roadmap before reusing earlier evidence.

## References

Repository links pin the inspected code or proposal. Service documentation was
checked on 2 December 2026; those live interfaces can change independently.

[^1]: [Lading PR #439](https://github.com/leynos/lading/pull/439),
    [candidate design](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/release-candidates-design.md),
    [proposed ADR-017](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/adrs/adr-0017-publish-retained-release-candidates.md),
    and [phase 6 roadmap](https://github.com/leynos/lading/blob/553dc062a1160bd26d570c0acaa844ef56c537b1/docs/roadmap.md#6-retained-release-candidates-and-trusted-publishing).

[^2]: [Shared-actions tree](https://github.com/leynos/shared-actions/tree/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f),
    [install-tool](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/install-tool/action.yml),
    and [install-makeutil](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/install-makeutil/action.yml).

[^3]: Netsuke's
    [release workflow](https://github.com/leynos/netsuke/blob/b6498432e6c263343b5a5bfaf47737360dce3d22/.github/workflows/release.yml),
    [crate publisher](https://github.com/leynos/netsuke/blob/b6498432e6c263343b5a5bfaf47737360dce3d22/.github/actions/publish-crates-io/action.yml),
    [provenance checks](https://github.com/leynos/netsuke/blob/b6498432e6c263343b5a5bfaf47737360dce3d22/scripts/release_producer_provenance_checks.py),
    [GitHub reconciliation](https://github.com/leynos/netsuke/blob/b6498432e6c263343b5a5bfaf47737360dce3d22/scripts/release_reconcile_github.py),
    and [public consumer smoke](https://github.com/leynos/netsuke/blob/b6498432e6c263343b5a5bfaf47737360dce3d22/.github/actions/consumer-smoke/action.yml).

[^4]: Wireframe's
    [release workflow](https://github.com/leynos/wireframe/blob/70aab1e28e75fb4daad7db5b3f112e9830ca479a/.github/workflows/release.yml),
    [package workflow](https://github.com/leynos/wireframe/blob/70aab1e28e75fb4daad7db5b3f112e9830ca479a/.github/workflows/release-package.yml),
    [ADR020 on imported release helpers](https://github.com/leynos/wireframe/blob/70aab1e28e75fb4daad7db5b3f112e9830ca479a/docs/adrs/adr-0020-import-netsukes-release-verification-modules.md),
    [consumer smoke](https://github.com/leynos/wireframe/blob/70aab1e28e75fb4daad7db5b3f112e9830ca479a/scripts/release/consumer-smoke.sh),
    and [GitHub finalization](https://github.com/leynos/wireframe/blob/70aab1e28e75fb4daad7db5b3f112e9830ca479a/scripts/release/github-release.sh).

[^5]: [df12 documentation skills](https://github.com/leynos/df12-documentation-skills/tree/31eca2ba632481ab08b014e085392a750dfd5db1),
    especially the technical-design architecture contract and roadmap
    conventions.

[^6]: [Repository instructions](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/AGENTS.md)
    and [documentation style guide](documentation-style-guide.md).

[^7]: [ADR-0010: Merman installation trust](adrs/adr-0010-merman-binary-installation-trust.md).

[^8]: Existing
    [OIDC-based workflow resolver](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/resolve-workflow-source/action.yml),
    [release-mode helper](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/determine-release-modes/scripts/determine_release_modes.py),
    and [asset uploader](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/upload-release-assets/action.yml).

[^9]: GitHub's
      [reusable workflow reference](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations)
    and [workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax).

[^10]: GitHub's
       [OIDC with reusable workflows](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-with-reusable-workflows).

[^11]: crates.io's
    [GitHub claims](https://github.com/rust-lang/crates.io/blob/bbb4b36d512ef8e389ee73f18caba1edfb2ec494/crates/crates_io_trustpub/src/github/claims.rs),
    [token exchange](https://github.com/rust-lang/crates.io/blob/bbb4b36d512ef8e389ee73f18caba1edfb2ec494/src/controllers/trustpub/tokens/exchange/mod.rs),
    and [trusted-publishing documentation source](https://github.com/rust-lang/crates.io/blob/bbb4b36d512ef8e389ee73f18caba1edfb2ec494/svelte/src/routes/docs/trusted-publishing/%2Bpage.svelte).

[^12]: GitHub's
       [artefact REST API](https://docs.github.com/en/rest/actions/artifacts)
    and [rerun semantics](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs).

[^13]: Official authentication action at
    [`3268eb413133e2960fa4ae0e963ca76380c54cd9`](https://github.com/rust-lang/crates-io-auth-action/tree/3268eb413133e2960fa4ae0e963ca76380c54cd9),
    particularly `src/main.ts` and `src/post.ts`.

[^14]: [cv005-contracts package](https://github.com/leynos/shared-actions/tree/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/packages/cv005-contracts).

[^15]: GitHub's
       [workflow and job concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).
