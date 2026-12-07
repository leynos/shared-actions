# Shared Python release preparation design

Status: proposed; no actions or workflows in this document are implemented by
this change. Audience: shared-actions maintainers and Python package release
maintainers. Evidence reviewed: 2 December 2026.

## 1. Decision and conformance basis

Extract release identity checks, distribution collection, canonical-byte
selection, draft checkpointing, upload staging, final verification, and
telemetry into shared-actions. Keep package builds, distribution matrices,
installed-package probes, release triggers, and publishing authority in the
package repository. Invoke `pypa/gh-action-pypi-publish` directly from that
repository's normal workflow and protected environment.

The implementation has a pure reconciliation core and thin stage actions.
Reusable preparation and finalization workflows can follow once the stage
contracts work for both pure Python and native packages. This sequence permits
initial extraction without changing the attestation signer.

V1's complete shared lifecycle targets both PyPI and GitHub. Preparation-only
adoption uses identity and collection helpers, then stops or retains the
caller's existing GitHub-only lifecycle. It does not invoke a shared finalizer
with an absent PyPI destination.

The design answers the request for shared preparation derived from Cuprum and
FemtoLogging. The [roadmap](roadmap.md) owns implementation sequencing; the
[adoption guide](python-release-adoption-guide.md) owns repository-specific
transition guidance. No terms-of-reference document or `docs/context.md` exists
in the inspected shared-actions baseline. The request and this proposed design
supply the bounded scope; they do not constitute implementation approval or
evidence of deployment.

| Input                  | Exact inspected basis                                                                                                                                                                        | State and authority                                                                                                                     |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| shared-actions         | [46fdc68](https://github.com/leynos/shared-actions/tree/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f), including `AGENTS.md` and `docs/documentation-style-guide.md`                             | Current implementation and contribution rules; no Python preparation action family or roadmap.                                          |
| Cuprum                 | [8fde6bf](https://github.com/leynos/cuprum/tree/8fde6bf9b10aaffe5c69e364565211bb0bf05860), `.github/workflows/release.yml` and `scripts/release_*.py`                                        | Implemented reference for reconciliation, verification adapters, and mixed distributions.                                               |
| FemtoLogging           | [161cf13](https://github.com/leynos/femtologging/tree/161cf13973ed256d4a87a069906c383bc48f5ac5), `.github/workflows/release.yml` and release helpers                                         | Implemented reference for native distribution coverage, grouped attestations, and recovery.                                             |
| Documentation contract | [df12-documentation-skills at 31eca2b](https://github.com/leynos/df12-documentation-skills/tree/31eca2ba632481ab08b014e085392a750dfd5db1), `skills/tech-design-doc` and `skills/roadmap-doc` | Governs architectural traceability, verification obligations, and outcome-oriented planning.                                            |
| Existing work item     | [shared-actions #527](https://github.com/leynos/shared-actions/issues/527)                                                                                                                   | Open proposal to adopt Cuprum's release pattern; its suggested extension of the existing uv action does not settle this design.         |
| Related Rust proposal  | [Lading PR #439 at 824c42e](https://github.com/leynos/lading/blob/824c42e0d9f8ee476498437a880ccfcc6244b0a5/docs/release-candidates-design.md)                                                | Proposed retained `.crate` candidates and crates.io publication; neither an implemented dependency nor the owner of Python publication. |

Table 1: Conformance basis and acceptance state.

The repository snapshots establish implementation facts, not live PyPI
publisher registrations, environment protections, or successful execution of
this proposal. Recheck affected claims after a source revision, release,
upstream proposal, or external service contract changes.

## 2. Baseline and required outcomes

### 2.1. Reuse and gaps in the existing pipelines

Cuprum supplies a standard-library reconciliation core and separate adapters
for GitHub operations and provenance verification. Its release chooses existing
PyPI bytes before GitHub assets and fresh build outputs, uploads missing files,
and verifies destination hashes. Its pure wheel, stable application binary
interface (ABI) native wheels, and sdist exercise a mixed inventory. Preserve
those decision rules while removing the hard-coded package index and tightening
source-digest and complete-evidence checks across every recovery path.

FemtoLogging supplies a larger per-interpreter native matrix, explicit sdist
checks, and grouped wheel/sdist provenance bundles. Its bundle parsing checks
subject coverage but does not establish cryptographic authenticity. Extraction
must combine complete coverage with cryptographic verification; copying either
repository alone would preserve the other's missing guarantee. The exact
baseline workflows and helpers appear in Table 1.

Keep caller-owned release acceptance outside the generic stages. For example,
FemtoLogging's current
[developer guide](https://github.com/leynos/femtologging/blob/161cf13973ed256d4a87a069906c383bc48f5ac5/docs/developers-guide.md#source-side-migration-examples)
requires its picologging migration baseline with separately provisioned Python
3.12 and `picologging==0.9.3`. Extraction must preserve that gate without
turning it into a requirement for every Python package.

The existing
[release-to-pypi-uv action](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/release-to-pypi-uv/action.yml)
builds and publishes in one job and expects an already-published GitHub
release. It does not provide the proposed retained-artefact lifecycle. The
existing
[upload-release-assets action](https://github.com/leynos/shared-actions/blob/46fdc6895e463f3b4eb6f015cdb983ba4b4e705f/.github/actions/upload-release-assets/action.yml)
defaults to clobbering and targets native application assets. Neither action
should silently acquire new Python release semantics.

### 2.2. Requirements and concern-driven views

| ID    | Required outcome                                                                                              | Design response                                 | Verification |
| ----- | ------------------------------------------------------------------------------------------------------------- | ----------------------------------------------- | ------------ |
| PYR-1 | The package repository retains release authority; builds and probes receive no publishing credential.         | Stage ownership and local publisher, §§3 and 6. | V-1          |
| PYR-2 | Every release has an immutable source identity and an explicit, complete distribution inventory.              | Policy, collection, and receipts, §4.           | V-2          |
| PYR-3 | Every required destination converges on the same accepted bytes without overwriting existing files.           | Reconciliation and guarded mutation, §5.        | V-3, V-5     |
| PYR-4 | Cryptographic evidence covers every canonical filename/digest pair and the approved source/signer identities. | Evidence admission, §§4.3 and 6.2.              | V-4          |
| PYR-5 | Validation applies to the selected bytes; retries reuse them without rebuilding.                              | Probe binding and recovery, §§4.4 and 5.3.      | V-3, V-5     |
| PYR-6 | Maintainers can extract shared mechanics without losing package-specific guarantees.                          | Staged adoption, §7 and the adoption guide.     | V-6          |

Table 2: Requirements and their verification obligations.

For package maintainers, the ownership and permissions tables answer which work
remains local. For action maintainers, the data contracts and transition table
define interfaces and failure states. For release reviewers, the verification
and gap records identify which claims still need evidence. These views share
the requirement IDs above rather than creating parallel contracts.

Non-goals are a universal native build matrix, arbitrary build hooks in
privileged jobs, guaranteed reproducible builds, registry transactions,
automatic repair of conflicting published files, and a shared PyPI publisher
identity. Rust crate publication remains outside this Python distribution
contract.

## 3. Components and ownership

### 3.1. Proposed repository layout

| Location                                        | Responsibility and reuse                                                                                                                          |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `workflow_scripts/python_release/`              | Deterministic identity, inventory, evidence-coverage, reconciliation, and outcome types; adapt Cuprum/FemtoLogging's existing Python logic.       |
| `workflow_scripts/python_release/adapters/`     | GitHub/PyPI observations, archive metadata, signature verification, and guarded effects; explicit boundaries around network and subprocess calls. |
| `.github/actions/<stage>/action.yml`            | Thin action entry points listed in Table 4; resolve helpers from their own pinned action source.                                                  |
| `tests/python_release/`                         | Shared behavioural fixtures, property checks, and adapter contracts implementing §8 obligations.                                                  |
| `.github/workflows/python-release-prepare.yml`  | Later reusable orchestration of the established preparation stages.                                                                               |
| `.github/workflows/python-release-finalize.yml` | Later reusable verification and GitHub finalization; never PyPI publishing.                                                                       |

Table 3: Proposed locations; none exists because of this documentation change.

Use standard-library Python for the pure decision core to retain the existing
tested domain logic and avoid package installation in publishing jobs. This is
a justified exception to the repository's general TypeScript preference for
complex new actions. Controlled adapters may use established packaging parsers
and GitHub's verifier; the standard-library constraint does not justify writing
a new PEP 440 parser or signature verifier. Install any metadata parser in an
unprivileged preparation job from a reviewed, constrained dependency set.

### 3.2. Stage action contracts

All names and input/output concepts below are proposed. Schema implementation
will settle serialization and action metadata before an action release.

| Proposed action             | Required inputs                                                                          | Outputs and effects                                                                                                                                                            |
| --------------------------- | ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `validate-python-release`   | Trusted source repository/SHA/ref, project, version-source selectors, tag policy.        | Raw and normalized version, release identity, policy digest; fail on disagreement. No network mutation.                                                                        |
| `collect-python-dist`       | Identity, expected inventory, exact producer artefact IDs and run identity.              | Validated distribution manifest and retained candidate artefact ID/digest; reject duplicate paths, incomplete slots, or contradictory metadata.                                |
| `snapshot-python-release`   | Candidate receipt, trusted policy, registry target, accepted signer policy.              | Read-only remote observations, canonical plan, retained canonical files and evidence with a new receipt. No destination writes.                                                |
| `checkpoint-python-release` | Canonical receipt, authenticated current-run probe results, current remote observations. | Create or resume a draft; attach missing canonical distributions, manifest, and original verified build evidence. A complete public release may supply a read-only checkpoint. |
| `stage-pypi-upload`         | Checkpoint receipt and exact retained artefact, selected index.                          | Directory containing only currently missing distributions, upload count, and observation digest. Recheck hashes; never build, import the package, or publish.                  |
| `finalize-python-release`   | Checkpoint receipt, selected index, GitHub tag/release identity.                         | Verify complete destination inventory, hashes, source/evidence coverage, then publish the draft or report a proved no-op.                                                      |
| `release-telemetry`         | Phase, outcome, receipt identifier, bounded counts and timings.                          | Structured job summary and diagnostic report; never change a release decision or conceal its failure.                                                                          |

Table 4: Proposed stage actions and their minimum contracts.

Checkpointing is a separate action because canonical-byte selection must remain
read-only until package probes succeed. Combining the two would either grant
probes release-write authority or checkpoint files that the selected validation
policy has not accepted.

The caller owns triggers, tag protection, environment approval, the build and
probe graph, supported platforms, release notes, and expected inventory. It
also owns direct calls to the attestation and PyPA publishing actions in the
first extraction. Shared actions accept structured data, not shell command
strings or arbitrary hooks.

### 3.3. Execution order and permissions

| Job role         | Predecessors and work                                                                                                       | Maximum required token permissions                                                      |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Identity/build   | Validate the tag; build package-specific outputs at the approved source SHA. Builds may run alongside the identity check.   | `contents: read`; no OIDC.                                                              |
| Collection/probe | Require successful identity check and builds; collect exact artefact IDs and run fresh-artefact probes.                     | `contents: read`, `actions: read`; no OIDC.                                             |
| Fresh provenance | Require accepted identity and successful build/probe jobs; download their exact artefacts and attest distribution subjects. | `contents: read`, `actions: read`, `attestations: write`, `id-token: write`.            |
| Snapshot         | Observe existing drafts, verify evidence, and choose canonical bytes; perform no writes.                                    | `contents: write` for draft visibility, `actions: read`, `attestations: read`; no OIDC. |
| Canonical probe  | Run package-owned probes for recovered files, or authenticate matching fresh probe outputs.                                 | `contents: read`, `actions: read`; no OIDC or release writes.                           |
| Draft checkpoint | Require canonical probe success; recheck state and retain canonical files/evidence.                                         | `contents: write`, `actions: read`, `attestations: read`; no OIDC.                      |
| PyPI publisher   | Require checkpoint success; download its exact artefact, stage missing files, directly invoke PyPA once.                    | `contents: read`, `actions: read`, `id-token: write`; no GitHub release writes.         |
| Finalization     | Require successful publication or verified absence of missing uploads; reread both destinations and finalize.               | `contents: write`, `actions: read`, `attestations: read`; no OIDC.                      |

Table 5: Job boundaries. OIDC means OpenID Connect; unspecified permissions are
denied by workflow-level `permissions: {}`.

GitHub's
[release listing contract](https://docs.github.com/en/rest/releases/releases#list-releases)
limits draft visibility to identities with push access. The isolated snapshot
job therefore needs draft-capable credentials despite making no writes. Its
adapter must use read operations only, and a canary must demonstrate visibility
of an actual draft. A response obtained without that authority cannot establish
draft absence. Keep package probes and project code out of this job.

Package installation, metadata execution, builds, and smoke tests belong in the
unprivileged jobs. The attester and publisher only process accepted files with
pinned infrastructure. A hosted attester does not prove that an external build
runner was uncompromised. Package authors must retain their own build runner
trust policy.

Use per-repository, per-tag concurrency with `cancel-in-progress: false`. Use
GitHub-hosted Ubuntu for the PyPA action, with the local `pypi` environment.
TestPyPI uses its own job, environment, registration, and index policy. A
preparation-only invocation has no publisher job or destination mutation.

## 4. Identity, inventory, and evidence contracts

### 4.1. Trusted policy and archive inspection

The policy comes from the reviewed caller workflow/source revision. A manifest
downloaded from a release cannot define the expected inventory that validates
itself. The collector resolves declared wheel slots against parsed wheel tags,
requires exactly one sdist, and rejects extra distributions unless the policy
explicitly names them. Native policies enumerate Python/ABI/platform slots;
they cannot use an observed directory listing as their completeness criterion.

This illustrative policy describes Falcon-Pachinko's pure distribution shape.
It is a proposed schema example, not an available action configuration:

```yaml
schema: 1
project: falcon-pachinko
version-sources:
  - path: pyproject.toml
    key: project.version
tag-prefix: v
expected-distributions:
  sdist-count: 1
  wheel-tags:
    - py3-none-any
validation-profile: falcon-archive-and-isolated-install
destinations:
  - pypi
  - github
published-github-release: immutable
```

The version gate compares the raw tag after removing its declared prefix with
the declared source version. The archive adapter separately compares normalized
project names and PEP 440 versions with wheel `METADATA`, sdist `PKG-INFO`, and
parsed filenames. For example, `0.1.0-alpha3` normalizes to `0.1.0a3`; archive
normalization must not accidentally relax the caller's literal tag policy.
Resolve inherited Cargo workspace versions explicitly when the package declares
them. Do not treat every repository containing `Cargo.toml` as a native package.

Inspect archives without importing package code or extracting arbitrary paths.
Reject duplicate basenames, symlinks, path traversal, unexpected file types,
ambiguous metadata, excessive archive sizes, and duplicate inventory slots.
Download each source artefact to its own directory before collection;
flattening first can overwrite the evidence of a duplicate. Bound sizes and
extraction ratios in the schema and report which limit failed.

### 4.2. Manifests and producer receipts

The immutable distribution manifest records schema version, release identity,
policy digest, and a sorted list of files with basename, kind, size, SHA-256,
normalized metadata, and wheel tags where applicable. Keep the fresh build
manifest separate from the canonical selection manifest and execution report.
Reconciliation must not rewrite the historical build record.

A receipt locates an artefact and binds its manifest to trusted workflow
outputs. Its minimum fields are illustrated below. Numeric IDs and repeated
digests are synthetic fixtures, not real release evidence:

```json
{
  "schema": 1,
  "repository": "leynos/falcon-pachinko",
  "source_sha": "97807054746dbff446860898b6dd989a50d0535a",
  "source_ref": "refs/tags/v0.1.0-alpha3",
  "project": "falcon-pachinko",
  "version": "0.1.0a3",
  "producer": {
    "workflow_path": ".github/workflows/release.yml",
    "run_id": 123456,
    "run_attempt": 1,
    "job_id": 234567
  },
  "artifact": {
    "id": 345678,
    "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  },
  "manifest_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "policy_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
}
```

Artefact archive digests, manifest digests, and distribution digests describe
different byte sequences. Verify each at its own boundary. Use immutable
artefact IDs, bind the producer repository/run/attempt, and forbid selecting
the latest artefact by name. GitHub's
[upload action contract](https://github.com/actions/upload-artifact) assigns a
new ID after overwrite; the proposed contract forbids overwriting a retained
handoff. Pin a reviewed
[download action revision](https://github.com/actions/download-artifact) that
fails on digest mismatch and explicitly preserve that failure behaviour.

The JSON alone grants no trust. Same-run consumers receive IDs and digests
through trusted `needs` outputs, verify GitHub artefact metadata and downloaded
bytes, and check the source/policy binding. An arbitrary receipt from a
dispatch input cannot establish any of those claims.

### 4.3. Cryptographic admission and complete coverage

Adapters verify signatures before supplying evidence to the pure core. Enforce
the approved repository, signer workflow and revision, source ref and SHA,
predicate, and subject digest. The core receives structured verified claims; it
never treats a parsed bundle or `verified: true` in JSON as authenticity.

Retain existing grouped attestations. Form the union of authenticated
`(filename, SHA-256)` pairs and require coverage of the entire canonical
inventory. Extra authenticated subjects may remain unused; they cannot add
files to the release. Reject duplicate or ambiguous subjects within one
statement. Separate authenticated statements may contain the same filename with
different digests: count only the exact selected pair. Different producer runs
may supply different selected files when every contributing statement satisfies
the same release-source and accepted signer policy. Preserve the original
signed bundles without editing subjects. Such a mixed set does not claim
provenance from a single build.

This avoids forcing per-file signing solely for extraction. Distribution
coverage and attestation coverage remain separate checks: a valid signature on
every received file does not establish that a missing platform wheel exists.

Define two independent evidence policies. Build/source evidence uses the
original GitHub build provenance under the SLSA framework, the accepted build
signer revision, and exact source and distribution subjects. Publication
evidence uses each file's
[PyPI Publish attestation](https://docs.pypi.org/attestations/publish/v1/) from
the selected index's [Integrity API](https://docs.pypi.org/api/integrity/).
Cryptographically verify the publish predicate, distribution name/digest, and
expected local publisher/source identity. Metadata naming a publisher is not a
signature check. Publication evidence establishes publisher intent; it does not
replace build/source evidence or prove successful package probes.

Use the reviewed public Python verification API of
[pypi-attestations](https://github.com/pypi/pypi-attestations) and its
signature verifier in a constrained adapter environment, rather than depending
on its experimental CLI or writing cryptography in the core. Add explicit
policy checks for authenticated source claims and the expected local workflow;
repository-only verification is insufficient. Keep this environment out of the
OIDC publisher. Moving the build attester later changes only the build signer
policy, never the required local PyPI publisher identity.

### 4.4. Bind package probes to selected bytes

Probe results must cover the canonical file digests required by the caller's
validation profile. A fresh wheel A passing tests cannot validate an existing
wheel B with the same filename but a different hash.

For fresh files, v1 accepts the current run's successful build/probe dependency
and exact artefact outputs, including an earlier attempt of that run. Record
the input artefact ID/digest, tested filename/digest set, producer job IDs,
source SHA, and probe policy/workflow revision. The adapter authenticates the
job state and its workflow-defined artefact binding. A successful job name or a
receipt's `success` field alone does not establish that link.

For recovered files without that binding, run the package-owned probes again in
an unprivileged job against the selected retained bytes. V1 does not import
arbitrary historical validation receipts. A future authenticated validation
statement may avoid repeated probes, but it needs its own approved contract.
Check successful producing and probing jobs, not success of the whole original
workflow: publication may have failed after valid artefacts existed.

## 5. Reconciliation, publication, and recovery

### 5.1. Deterministic canonical-byte selection

Adapters collect complete paginated inventories, fetch actual bytes, inspect
metadata, hash content, and verify evidence. They distinguish confirmed
absence, verified presence, unknown state, invalid evidence, and conflict. HTTP
failures, truncated listings, inaccessible assets, or invalid signatures never
mean absence. Restrict download origins and redirects to the selected registry
and GitHub asset services; never follow an arbitrary URL supplied by a receipt.

For each expected filename, select verified PyPI bytes, then verified GitHub
bytes, then verified fresh bytes. PyPI precedence does not authorize resolving
a disagreement between existing destinations by overwriting GitHub.

| PyPI observation   | GitHub observation                 | Decision                                                   |
| ------------------ | ---------------------------------- | ---------------------------------------------------------- |
| Verified A         | Verified A                         | Retain A; verify validation and complete release coverage. |
| Verified A         | Confirmed absent                   | Retain A; checkpoint the missing GitHub asset in a draft.  |
| Confirmed absent   | Verified A                         | Retain A; stage the missing PyPI upload.                   |
| Confirmed absent   | Confirmed absent                   | Use accepted fresh bytes.                                  |
| Verified A         | Verified B, where A differs from B | Conflict; make no destination changes.                     |
| Unknown or invalid | Any state                          | Stop; do not fall back to fresh bytes.                     |
| Any state          | Unknown or invalid                 | Stop; do not fall back to fresh bytes.                     |

Table 6: Per-file decisions, subject to the complete-inventory checks.

Fresh bytes differing from an accepted existing copy are not themselves a
destination conflict. Select the existing copy, retain its original evidence,
and satisfy §4.4 for those bytes. The plan records selection reasons, expected
observations, missing destinations, and required evidence. It contains data,
not executable commands. Invalid input produces diagnostics before any write.

### 5.2. Checkpoint, stage, and finalize

After canonical probes succeed, checkpoint the files and verified bundles in a
GitHub draft before requesting PyPI publication. Use explicit asset IDs and
missing-name uploads without clobber. New-policy evidence assets include the
producer run and attempt to avoid name reuse. Historic releases retain their
existing names under the legacy policy in §7.

Reobserve relevant state immediately before mutation. A concurrent arrival with
the same verified bytes may converge; a different digest stops execution.
GitHub/PyPI do not offer a joint compare-and-swap transaction, so verify the
complete resulting state after effects as well. The PyPI
[upload API](https://docs.pypi.org/api/upload/) publishes one file per request;
partial publication is an expected state.

Require GitHub's
[immutable releases](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
for new-policy production publication. Confirm that setting during adoption;
release jobs do not acquire administration privileges. This server-side guard
rejects an asset write if another actor publishes the draft after the last
read. Workflow concurrency alone cannot enforce that invariant against other
writers. A failed upload leaving an empty `starter` asset, described in the
[release asset API](https://docs.github.com/en/rest/releases/assets), is a
checkpoint failure requiring explicit draft cleanup, not permission to clobber
or a claim of automatic recovery.

`stage-pypi-upload` downloads and verifies the checkpoint artefact, rereads
PyPI, and copies only missing distributions to a clean upload directory. It
never copies manifests, bundles, or helpers into that directory. The local
publisher invokes the PyPA action once if the count is positive, with trusted
publishing and publication attestations enabled. An empty staging directory
skips the upload, not final verification. Do not use `skip-existing` as a
substitute for comparing actual bytes and required evidence.

Finalization requires the full expected distribution inventory at both
destinations, matching hashes, accepted source/build evidence, and the required
PyPI publication evidence. Verify attached bundles against downloaded files,
not merely bundle presence. Declare GitHub asset classes explicitly:
distributions, canonical manifest, and approved evidence. Unexpected or
duplicate assets fail the new-policy inventory check.

Fetch per-file publication provenance through
`/integrity/<project>/<version>/<filename>/provenance` after upload. Verify it
under the separate publication policy in §4.3; bounded visibility polling also
covers this evidence. The GitHub checkpoint retains original build bundles; it
need not attach the later PyPI publication attestations as GitHub assets.

Immediately before undrafting, reread the draft release's asset names, IDs, and
digests, and fail when any differs from the inventory and hashes already
checked. Only then undraft the GitHub release. No server-side guard prevents a
draft write in the residual window between that reread and the undraft call:
immutable releases reject an asset write only once another actor has published
the draft, so a writer with `contents: write` can still change the assets that
the undraft publishes. The reread bounds that window but cannot eliminate it.

An already-public release is immutable: a complete verified release returns a
read-only no-op; missing, conflicting, or unacceptable assets fail without
adding files. A no-op must record the checks establishing completeness and
identity, not just an empty upload list.

A public GitHub release with its complete accepted GitHub inventory and build
evidence may supply a read-only checkpoint for missing PyPI files. It cannot
acquire a new manifest or bundle during that recovery. Full release success
still requires the complete PyPI state and publication evidence.

### 5.3. Retry and retention contract

Rerun failed publication/finalization jobs against the same checkpoint receipt
and immutable artefact. The producer attempt may differ from the consumer
attempt. A timeout after a successful upload must converge by observing the
same bytes; it must not trigger a rebuild or upload replacement.

Persist manifests and original verified bundles before the first PyPI upload.
Declare artefact retention explicitly and record expiry in the operational
report. The initial stage release stops if its retained handoff is missing or
expired. The later remote-copy recovery slice may reconstruct the exact
canonical set from verified remote copies, check the same source and inventory
policy, and re-probe recovered files. A missing file with no retained verified
copy is a recovery failure; a new build is not a substitute for that file.

The initial release permits automatic recovery within the same workflow run and
attempts while its retained handoff remains available. A cross-run recovery
entry point must validate the supplied producer repository, run, source,
artefact metadata, signatures, and current policy before accepting its receipt.
It never accepts a saved `verified` flag. Implement that admission path as a
separate roadmap slice rather than broadening the first release.

GitHub currently permits
[reruns within 30 days and at most 50 reruns](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs).
Same-run continuation therefore applies only while the original run remains
rerunnable. A retained draft preserves bytes and evidence beyond that window,
but automatic continuation then requires both cross-run admission and any
necessary remote-copy recovery. Until those capabilities exist, report an
explicit recovery stop. Cross-run publishing must also execute with
authenticated source claims matching the approved release; checking out an old
tag in a run for `main` cannot establish them.

Bound external requests and index visibility polling. Carry over the existing
HTTP retry classifications, with at most six transient fetch attempts and ten
post-upload visibility checks as initial limits; publish the actual backoff and
total job deadline with the implementation. An exhausted bound reports
unknown/incomplete state and preserves the checkpoint. Telemetry failure may
not convert success into a release failure or mask an existing failure.

## 6. External trust boundaries

### 6.1. Local PyPI authority

PyPI's current
[trusted-publishing restrictions](https://docs.pypi.org/trusted-publishers/troubleshooting/)
exclude reusable workflows as trusted publishers. The
[PyPA action's contract](https://github.com/pypa/gh-action-pypi-publish) also
excludes calling it from a composite. Shared preparation helpers are compatible
with that boundary; wrapping the publishing action is not.

Register the adopting owner/repository, local workflow filename, and
environment according to PyPI's
[publisher configuration](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).
The shared-actions repository is not the publisher registration. An input named
`environment` cannot create or protect the caller's environment. Inspect that
configuration during adoption; this source review cannot establish it.

Use reviewed full commit SHAs for shared and third-party actions, checkout the
approved source SHA with `persist-credentials: false`, and keep broad inherited
secrets out of the graph. Restrict publication to the repository's approved
release events; do not use pull-request execution to acquire publishing
authority. A rehearsal uses a separate TestPyPI identity or preparation-only
mode with no writes.

### 6.2. Source identity and signer migration

Use a reviewed GitHub CLI version containing the relevant attestation fixes,
with 2.102.0 as the minimum baseline inherited from Cuprum. Check the current
[verification interface](https://cli.github.com/manual/gh_attestation_verify)
and
[workflow-identity advisory](https://github.com/cli/cli/security/advisories/GHSA-wjmr-j3rp-mh2g)
when pinning the tool. Enforce `--signer-workflow`, `--signer-digest`,
`--source-ref`, and `--source-digest` as appropriate to the approved policy.

A reusable attester changes the signer workflow. Keep caller source identity
separate from the shared signer repository/path/SHA, as documented in GitHub's
[reusable attestation guidance](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/increase-security-rating).
An arbitrary checkout override does not change the caller identity in the
attestation certificate. Reject disagreement between the approved release
source and the run's authenticated source identity.

When reusable orchestration arrives, resolve helper code with
`job.workflow_repository` and `job.workflow_sha` from GitHub's
[workflow identity context](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#example-usage-of-job-context-workflow-identity).
Those values identify the defining workflow's immutable revision. Do not fetch
helpers from `main`, use the caller's SHA for shared-actions, or grant OIDC
merely to discover source paths. Confirm platform availability before extending
the design to GitHub Enterprise Server.

## 7. Alternatives, migration, and compatibility

Extending `release-to-pypi-uv` would preserve a build-and-publish job and
reverse the proposed draft/finalization sequence. Keep its published contract
separate; deprecation or migration of its existing external consumers requires
an explicit later decision. The proposal does not remove it.

A universal `publish-python.yml` is incompatible with the selected direct PyPA
trusted-publishing boundary. A universal native wheel builder would also absorb
package-specific ABI, platform, licence, and runtime acceptance rules. Start
with stage composites and local graphs. A constrained pure-Python builder and
reusable preparation/finalization workflows are later conveniences.

Extract private Python helpers and their callers atomically. No deprecated
imports, aliases, or compatibility façades are required for private, test-only,
pre-1.0, or unreleased source APIs. New stage interfaces remain proposals until
their first release. The existing released v1 action and persisted public
release records are different surfaces with real consumers.

Release each implemented action independently under the repository's
`<action-name>-vX.Y.Z` convention. Consumers pin reviewed full commit SHAs;
implementation work must add each action's own metadata, usage, tests, and
changelog before publishing its tag.

Preserve existing releases' filenames, hashes, signer identities, and bundle
names as durable data. A migration declares the first new-policy release and a
bounded legacy policy identifying older release/source/signer combinations. Do
not accept every historic signer for every new release or rewrite old signed
payloads. Falcon-Pachinko and rust-prover-tools already enforce public-release
immutability; preserve that guarantee. Cuprum/FemtoLogging adoption must
explicitly accept the stricter public-release recovery rule.

The four worked adopters exercise different boundaries: Falcon-Pachinko retains
strong existing verification; Lading adds byte reconciliation to its own pure
Python CLI release; rust-prover-tools can begin with GitHub-only preparation;
Stilyagi can prepare native distributions while resolving its PyPI project
identity. Their exact baselines and probes belong in the
[adoption guide](python-release-adoption-guide.md).

## 8. Verification obligations and open gaps

### 8.1. Acceptance evidence

All obligations below are planned and undischarged. This documentation change
validates document structure and illustrative syntax; it does not run a release
or prove the proposed implementation. Tests must exercise the actual pure
decision functions and adapter contracts, not a separate model that merely
repeats the specification.

| ID  | Property, scope, and method                                                                                                                                                      | Witness, negative control, and discharge condition                                                                                                                                                                                                                                                                                                                                                       |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| V-1 | PYR-1: workflow contract checks plus a real TestPyPI canary establish local publisher identity and job permission boundaries.                                                    | A normal local publisher succeeds; moving it into a reusable workflow/composite, adding a project hook, or broadening permissions fails the contract check. Record the registered workflow/environment and pinned revisions.                                                                                                                                                                             |
| V-2 | PYR-2: archive/receipt fixtures exercise explicit expected inventory and normalized internal metadata; property checks cover filenames, duplicate slots, and order independence. | A complete pure and native inventory passes; missing one required wheel, duplicate paths, wrong project metadata, or altered artefact/manifest digest fails for that reason. Record generator bounds and reached classes.                                                                                                                                                                                |
| V-3 | PYR-3/PYR-5: enumerate the five observation classes per destination and generate operation sequences through the actual core.                                                    | Reach fresh, partial, complete, unknown, invalid, and conflicting states. The same bytes converge without clobber; treating unknown as absent or accepting A's probes for B fails. Record maximum files/sequence length; bounded search is not an all-input proof.                                                                                                                                       |
| V-4 | PYR-4: verifier integration plus coverage fixtures establish signature, source, signer, and exact subject checks.                                                                | Accept separate authenticated groups with different digests for one filename when every selected pair has coverage; ignore unused pairs. Reject forged JSON, wrong source/signer, missing coverage, and duplicate or ambiguous subjects within one statement. Valid build evidence cannot replace missing or wrong PyPI publication evidence. Invoke real verifiers, not mocks that assert authenticity. |
| V-5 | PYR-3/PYR-5: multi-system canary exercises interruption, lost responses, delayed visibility, and same-byte/different-byte concurrent arrivals.                                   | Interrupt after one PyPI file, rerun with original artefact IDs, and publish only the remainder. A different remote digest fails without replacement. A missing attestation defeats an otherwise empty-upload no-op. Capture run/attempt IDs, digests, state observations, and final verification.                                                                                                       |
| V-6 | PYR-6: adopter contract checks and real isolated installations preserve the package-specific outcomes in the guide.                                                              | Exercise pure Python, stable-ABI, and per-interpreter native cases; deliberately select a wrong interpreter/wheel or remove a required package resource and show the corresponding probe fails. Record each adopter's actual rollout status.                                                                                                                                                             |

Table 7: Verification obligations, witnesses, and negative controls.

The external axioms are GitHub's authenticated run/artefact metadata and
signature identity, SHA-256 collision resistance, PyPI's documented upload and
index interfaces, and the pinned tools' verification contracts. Adapters must
check repository-owned configuration, pagination, error classification, and
actual bytes at those boundaries. None of these checks proves a package benign,
its build reproducible, or a runner uncompromised. No SLSA level is claimed.

For canary installs, obtain dependencies separately from PyPI, then install the
exact canary wheel from TestPyPI with dependency resolution disabled. Do not
combine the two indexes with `--extra-index-url`; follow the
[TestPyPI guide](https://packaging.python.org/en/latest/guides/using-testpypi/).
Use a disposable, explicitly registered test project; no adopter's production
release is necessary to discharge the integration experiment.

### 8.2. Gap ownership and unblock conditions

| Gap | Requirement and baseline mismatch                                                                                                      | Owner and disposition                                                             | Unblock condition                                                                                                                            |
| --- | -------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| G-1 | PYR-1/PYR-2: shared-actions lacks the stage contracts and explicit policy/receipt schemas.                                             | shared-actions maintainers; proposed capability work.                             | Approve the schema and local authority boundary; implement V-1/V-2 checks.                                                                   |
| G-2 | PYR-3/PYR-4: reference implementations provide different subsets of cryptographic verification, complete coverage, and source binding. | shared-actions maintainers; proposed extraction and verification work.            | Satisfy V-3/V-4 without weakening either reference's relevant guarantee.                                                                     |
| G-3 | PYR-5: recovery needs exact selected-byte probe binding and a retained evidence checkpoint.                                            | shared-actions and package maintainers; proposed lifecycle work.                  | Demonstrate V-5 using unchanged artefacts across attempts; cross-run admission follows separately.                                           |
| G-4 | PYR-6: adopters have different inventories, published-release contracts, and project prerequisites.                                    | Each adopter's maintainers; proposed rollout work.                                | Complete that repository's acceptance conditions in the guide; Stilyagi's project-name decision blocks only its production PyPI publication. |
| G-5 | PYR-1/PYR-4: reusable attestation changes signer identity.                                                                             | shared-actions maintainers and consumers; deferred from initial stage extraction. | Approve explicit new/legacy signer policy and pass the source/signature negative controls before moving the attester.                        |

Table 8: Actionable gaps; proposed deferrals require design acceptance.

## 9. Implementation handoff and deferred scope

The design is ready for a bounded implementation plan covering the stage
contracts and first pure-Python canary, subject to review of this proposal. The
receiving plan must pin this document's accepted revision and identify its PYR,
G, and V obligations, exact commands, rollback point, retained evidence, and
acceptance boundaries. No installed `execplans` skill or its template was
available during preparation; its current contract must be inspected at that
handoff. This document does not invent an alternative approval process.

The [roadmap](roadmap.md) sequences the pure-Python slice, retry recovery,
native reference adoption, and the four worked examples. A package migration
requires its own source/workflow review and observable acceptance evidence.
Design acceptance, implementation, verification, action release, and consumer
deployment remain distinct states.

Defer a generic native builder, automatic historical validation-receipt import,
per-file signing as a mandatory format, byte-reproducibility claims, additional
registries, and shared Python/Rust publication semantics. The proposed Lading
crate programme may share receipt vocabulary, but it does not block Lading's
own Python release or define this schema. Reconsider extensions only after the
core inventory, recovery, and authority boundaries have real evidence.
