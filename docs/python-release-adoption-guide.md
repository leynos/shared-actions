# Adopting shared Python release preparation

Status: proposed adoption guidance for unimplemented actions. This document
targets maintainers of `leynos/stilyagi`, `leynos/rust-prover-tools`,
`leynos/falcon-pachinko`, and `leynos/lading`. The inspected source revisions
below describe their baselines on 2 December 2026; they do not establish live
publisher settings or a completed migration.

The [design](python-release-preparation-design.md) defines the shared
contracts. The [roadmap](roadmap.md) sequences their implementation. Action
names in this guide are proposals, so the guide provides adoption steps and
acceptance conditions rather than paste-ready workflows using nonexistent
releases. Publish runnable, tested examples with the first implemented action
release.

## 1. Choose the adoption boundary

All four repositories can begin with credential-free preparation. Full PyPI
adoption additionally requires an owned distribution name, a registered trusted
publisher, a protected local workflow environment, and an accepted release
inventory. A repository need not change its publication destination to adopt
identity and collection checks.

The full shared lifecycle initially requires both PyPI and GitHub. A
GitHub-only preparation rollout retains its caller-local release lifecycle; it
does not invoke the shared finalizer without PyPI.

| Repository        | Observed distribution                                                   | Smallest useful adoption                                                                                    | Additional production prerequisite                                                                  |
| ----------------- | ----------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| Stilyagi          | Mandatory Maturin/PyO3 extension; Python 3.14; no publication workflow. | Retain native outputs and validate the declared platform inventory with the existing installed-wheel probe. | Resolve PyPI project identity; declare production wheel coverage and add an sdist.                  |
| rust-prover-tools | Pure Python/Hatchling; Python 3.14 metadata; GitHub-only wheel release. | Prepare a validated wheel and sdist while preserving the local GitHub-only lifecycle.                       | Explicitly adopt PyPI and expand the current wheel-only GitHub asset contract.                      |
| Falcon-Pachinko   | Pure Python/setuptools; Python 3.12+; attested reconciled release.      | Replace stage mechanics while preserving its cryptographic checks and immutable public releases.            | Qualify the publisher on supported hosted Ubuntu; retain the registered local identity.             |
| Lading            | Pure Python/setuptools CLI; Python 3.14; uv-based PyPI-first release.   | Add tag/metadata checks and retained artefacts, then replace filename-only reconciliation.                  | Add source/build evidence and direct local PyPA publication; preserve the Cuprum dependency policy. |

Table 1: Adoption boundaries. Each worked example supplies immutable source
links for its baseline.

## 2. Prepare a repository for the shared stages

### 2.1. Declare identity, inventory, and validation

Record the distribution name, raw tag/source version policy, normalized Python
version, supported Python versions, and exact wheel slots. Require one sdist
and declare which package data and licences it must contain. Record the
backend/tool versions and any build-constraints file with its digest. A
development lockfile does not necessarily constrain an isolated build backend.

Keep ABI, architecture, platform repair, and native runtime probes local. Each
validation profile must specify which retained artefacts it consumes and what
observable result qualifies them. Install outside the checkout without
development-only dependencies, so the source tree cannot mask missing wheel
contents. Test a wheel rebuilt from the sdist separately; it proves sdist
usability and must not replace the selected release wheel during retry.

### 2.2. Land preparation without publication

Keep the caller's build graph and pin every action to a reviewed full commit
SHA. Use `validate-python-release`, upload each successful build output
separately, then pass exact artefact IDs to `collect-python-dist`. Avoid
wildcard downloads followed by flattening; duplicate filenames must remain
detectable. Retain the manifest and output receipt with explicit retention.

Give these jobs only read permissions. Prove rejection of a wrong project,
wrong version, missing required wheel, duplicate basename, and altered
artefact. Record a successful preparation run and its source SHA, run/attempt,
artefact IDs, and digests. This is a usable first adoption even while
publication stays local or remains unavailable.

### 2.3. Adopt reconciliation and the evidence checkpoint

Keep attestation in the caller workflow for the first extraction. Introduce
`snapshot-python-release` to verify observations and select canonical bytes.
Retain the original verified bundles. Run local probes against recovered
canonical files where the current run's earlier probe results do not bind those
exact digests.

Snapshotting makes no writes but needs an isolated token with draft visibility;
the design grants its job `contents: write` for that API access. Verify an
actual draft is visible, and run no package probes or project code in that job.
A read-only token's incomplete view must never establish draft absence.

After probe success, use `checkpoint-python-release` to retain canonical files,
the manifest, and original evidence in a draft. The checkpoint must precede
PyPI publication. Use `stage-pypi-upload` to supply only missing distributions
and `finalize-python-release` to verify all required destinations before
undrafting. The publisher and attester execute no project code.

Declare the first release using this policy. Preserve old files and signed
bundles, and restrict any legacy signer policy to designated historic releases.
Moving attestation into a shared reusable workflow later changes its signer
identity and requires a separate verifier-policy migration.

### 2.4. Configure the local trusted publisher

Register the adopting repository, its actual local workflow filename, and its
environment with PyPI. The shared-actions repository is not the registration.
Use the selected distribution name from archive metadata, not an assumed name
derived from the repository. Inspect environment protections and tag/event
restrictions explicitly; this guide cannot verify account configuration.

The local publisher job uses GitHub-hosted Ubuntu, declares the matching `pypi`
environment, and receives `id-token: write` plus the read permissions needed to
retrieve the exact checkpoint artefact. It directly invokes
`pypa/gh-action-pypi-publish` once after staging, with publication attestations
enabled. Do not place that action inside a composite or reusable publisher.
These are current
[PyPI](https://docs.pypi.org/trusted-publishers/troubleshooting/) and
[PyPA action](https://github.com/pypa/gh-action-pypi-publish) constraints.

Keep workflow defaults at `permissions: {}` and assign permissions per job. Use
`cancel-in-progress: false` for the per-tag release concurrency group. A
separate TestPyPI job has its own environment, publisher registration, and
index. Preparation-only runs need none of these publisher credentials.

For the new full lifecycle, enable GitHub immutable releases and confirm the
setting during adoption. It provides the server-side guard against adding an
asset after another actor publishes a draft; the release token needs no
administration permission. This guide does not claim that any adopter already
has the setting enabled. See
[GitHub's release-management contract](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository).

### 2.5. Rehearse recovery before production cutover

Use a disposable registered TestPyPI project and an explicit test inventory.
Interrupt publication after one file, then rerun publication from the original
checkpoint. Require identical digests and upload only missing files. Exercise
unknown index state, wrong source/signer, a conflicting remote digest, and a
complete rerun that performs no asset writes. An empty upload directory still
requires final verification.

Obtain canary dependencies separately from PyPI, then install the exact test
wheel from TestPyPI without dependency resolution. Follow the
[TestPyPI installation guidance](https://packaging.python.org/en/latest/guides/using-testpypi/)
instead of combining production and test indexes with `--extra-index-url`.
Retain run IDs, artefact identities, and verification reports as adoption
evidence. Mark production adoption complete only after a reviewed consumer
change and a successful release using the implemented action revisions.

## 3. Adopt preparation for Stilyagi

The action names below describe proposed interfaces. These steps are an
adoption plan; the named interfaces await implementation and rehearsal.
Preparation can run without enabling publication to the Python Package Index
(PyPI).

### Confirm Stilyagi's observed baseline

At `db0bba2bca19f337ecf949c4c4785b67a4ff68b2`, Stilyagi declares distribution
`stilyagi`, version `0.1.0`, Python `>=3.14`, and Maturin `1.14.1`. The
extension is `stilyagi._stilyagi_rs`, built from
`crates/stilyagi-pyext/Cargo.toml`; its Cargo version inherits
`workspace.package.version`. The PyO3 dependency has no stable application
binary interface (ABI) feature. These declarations appear in:

- [Python metadata](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/pyproject.toml).
- [Workspace manifest](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/Cargo.toml).
- [Extension manifest](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/crates/stilyagi-pyext/Cargo.toml).

The
[smoke workflow](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/.github/workflows/smoke.yml)
runs `make release` on GitHub-hosted Linux, macOS, and Windows with Python
3.14. It uploads no distribution artefacts and publishes no release. These
host-native smoke builds do not declare a production architecture or manylinux
compatibility policy.

The
[README](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/README.md)
states that this project remains unpublished and that PyPI's `stilyagi` name
belongs to an unrelated tool. Resolve project ownership or the distribution
name before configuring a publisher. Changing an action input cannot rename
wheel metadata; a new distribution name requires matching build metadata.

### Prepare Stilyagi's distributions

1. Keep native build commands and platform choices in Stilyagi. Declare the
   production wheel inventory explicitly, including Linux compatibility and
   architecture coverage. Add one source distribution (sdist) and prove that
   its contents can build a wheel.
2. Introduce `validate-python-release` with `pyproject.toml` and the Cargo
   workspace as version authorities. Resolve inherited Cargo versions. For a
   tag-driven release, require the tag, declared versions, and built metadata
   to agree under the documented normalization rule.
3. Preserve the existing installed-wheel probe. The
   [Makefile](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/Makefile)
   creates `.venv-release-smoke`, installs from `dist` with `--no-index`,
   moves outside the checkout, and runs `python -m stilyagi.smoke`. The
   [probe](https://github.com/leynos/stilyagi/blob/db0bba2bca19f337ecf949c4c4785b67a4ff68b2/python/stilyagi/smoke.py)
   requires a Rust-backed Markdown extraction containing the expected heading.
   Keep this execution in a job without publishing credentials.
4. Upload successful build outputs separately and pass their exact artefact
   IDs to `collect-python-dist`. Bind the resulting manifest to the repository,
   full source commit, workflow run, attempt, package identity, and versions.
   Require the declared inventory and file digests; reject duplicate basenames
   or a missing leg. Retain the manifest with the distributions.
5. Stop here for preparation-only adoption. After resolving the package name,
   rehearse the snapshot, canonical probe, checkpoint, and staging sequence
   from §2.3 with TestPyPI. Keep the protected publisher job and direct
   `pypa/gh-action-pypi-publish` invocation in Stilyagi's local workflow.
   Introduce `finalize-python-release` only with the chosen GitHub release
   policy. Use `release-telemetry` for diagnostics, never as authorization.

### Accept Stilyagi's adoption

Require the installed probe to pass for every declared wheel target and the
collector to reject a missing wheel, wrong distribution name, changed version,
or substituted artefact. Download the prepared files by exact artefact ID and
verify their manifest and SHA-256 digests before publication. Name resolution
blocks PyPI activation; it does not block preparation checks. Record the first
successful rehearsal against the implemented actions before describing this
path as runnable.

## 4. Adopt preparation for rust-prover-tools

### Confirm rust-prover-tools' observed baseline

At `93d27adbb2c81753f63b42a3bb242e3dd996e838`,
[package metadata](https://github.com/leynos/rust-prover-tools/blob/93d27adbb2c81753f63b42a3bb242e3dd996e838/pyproject.toml)
declares `rust-prover-tools` version `0.1.0`, Python `>=3.14`, and
`hatchling.build`. It is pure Python, with `cuprum==0.2.0b2` and `cyclopts`
dependencies, and exposes `prover-tools`.

The
[release workflow](https://github.com/leynos/rust-prover-tools/blob/93d27adbb2c81753f63b42a3bb242e3dd996e838/.github/workflows/release.yml)
reacts to `v*.*.*` tags. A Linux job builds one wheel using Python 3.13; a
second job publishes it to GitHub using `github.token`. There is no PyPI job.
The separate cross-platform wheel workflow is outside this release path. Keep
the Kani snapshot programme separate from Python package publication.

### Preserve the release contract

The existing workflow creates or resumes a draft, uploads missing wheels
without replacement, downloads their bytes, and verifies the complete asset set
before publication. A matching published release succeeds without writes; a
mismatch fails. Its
[behavioural lifecycle tests](https://github.com/leynos/rust-prover-tools/blob/93d27adbb2c81753f63b42a3bb242e3dd996e838/tests/test_python_release_lifecycle.py)
exercise interrupted drafts, published no-ops, and inventory or byte
collisions. Preserve these outcomes and previously published artefacts.

### Prepare rust-prover-tools' distributions

1. Keep one Linux build job and use supported Python 3.14. Update the
   [workflow contract](https://github.com/leynos/rust-prover-tools/blob/93d27adbb2c81753f63b42a3bb242e3dd996e838/tests/test_python_release_contract.py),
   which currently pins Python 3.13. Add explicit tag/version validation;
   `gh release create --verify-tag` alone does not compare package metadata.
2. Add an sdist alongside the pure wheel for the proposed distribution
   contract, and verify wheel construction from it. Keep the build local until
   a shared pure-Python builder exists.
3. Add an installed-wheel check on Python 3.14 outside the checkout. Check
   distribution metadata and `prover-tools --help`, with declared dependencies
   prepared before any publishing job. This probe requires no prover download
   or proof execution.
4. Feed exact build artefact IDs into `collect-python-dist`. Require one pure
   wheel and one sdist with matching names, versions, source identity, and
   manifest digests. Preparation may stop here while the current GitHub-only
   lifecycle remains local.
5. For a deliberate dual-target cutover, register publishers and add
   `snapshot-python-release`, canonical probes, `checkpoint-python-release`,
   `stage-pypi-upload`, the local protected publisher, and finalization. Expand
   the GitHub inventory and its tests explicitly: the current contract rejects
   every asset beyond its wheels, including an sdist or provenance bundle.

### Accept rust-prover-tools' adoption

Require the installed-wheel check, manifest validation, interrupted-draft
recovery, and published no-op tests to pass. Reject changed bytes, foreign
source identities, and unexpected assets before publication. A GitHub-only
preparation rollout needs no PyPI registration. A dual-target rollout requires
a successful TestPyPI rehearsal and preservation of the no-overwrite contract.

## 5. Adopt preparation for Falcon-Pachinko

### Confirm Falcon-Pachinko's observed baseline

The inspected baseline is `97807054746dbff446860898b6dd989a50d0535a`.
Falcon-Pachinko is a pure Python package using `setuptools.build_meta`. It
requires Python 3.12 or later. Its declared version is `0.1.0-alpha3`; the
import package is `falcon_pachinko`. The local distribution action uses Python
3.13 and `uv build` to build an sdist, then a wheel from that sdist.[^1]

The six-job release workflow already reconciles canonical bytes across PyPI and
GitHub. It verifies carried files cryptographically, binds the exact filename
and digest through verifier output, and checks repository, workflow, tag, and
source identity. It uploads no assets to an already published GitHub release.
All six release jobs currently use `ubicloud-standard-2`.[^2]

### Migrate Falcon-Pachinko's stages

The shared action names below describe proposed interfaces. They are
unavailable until the corresponding implementation and acceptance tasks
complete.

1. Replace local version checking with `validate-python-release`. Preserve exact
   equality between the tag without its leading `v` and the source declaration.
   Compare distribution metadata using its normalized Python version separately.
2. Keep the caller's pure builder and package probes. Use `collect-python-dist`
   after those checks to validate the inventory and retain its producer
   receipt. A shared pure builder or reusable build workflow can follow
   independently.
3. Adopt snapshot, canonical probes, checkpointing, upload staging, and
   finalization (§2.3) only after their fixtures reproduce the existing
   canonical-byte and provenance rules. Retain the direct local PyPA publishing
   step, the `pypi` environment, and explicit job permissions. Move the
   publisher to the explicitly supported GitHub-hosted Ubuntu runner; other
   runner choices remain caller policy.
4. Preserve verification of the exact file, digest, repository, signer workflow,
   tag, and source commit. Keep attestation local initially. Moving its
   producer into a reusable workflow requires an explicit signer-identity
   migration and acceptance evidence; it cannot silently retain the old
   verifier policy.
5. Retain existing tag-named bundles and their relationship to published bytes.
   Any future per-file or producer-attempt naming policy must recognize
   existing releases and preserve their original evidence. `release-telemetry`
   can report bounded outcomes without changing admission decisions or
   requiring a sink.

### Preserve Falcon-Pachinko's probes and acceptance

The existing archive tests build one real sdist and wheel, check shipped files,
metadata and dependencies, and exclude test packages. The isolated installation
imports the package and testing helpers from `site-packages` without pytest,
then checks the fixture fallback. Keep these caller-owned checks. Add a probe
that consumes the exact retained distributions selected for publication, so a
separate successful rebuild cannot qualify different bytes.[^3]

Acceptance requires those checks to pass, malformed inventories to fail before
publication, and wrong file, digest, signer, tag, or source evidence to block
carry-over and finalization. A completed-release rerun must perform no asset
writes. Recovery must reuse the original admitted files and attestations; it
must never attach a rebuild's incompatible bundle.

### Resolve Falcon-Pachinko's prerequisites

Preserve the repository's tag restrictions and matching Trusted Publisher
registration. Qualify OIDC publication on the selected hosted Ubuntu runner.
The build requirements remain unconstrained beyond `setuptools>=61.0` and
`wheel`; the development lock does not lock isolated backend installation.
Build constraints and hashes need an explicit adoption decision, with existing
follow-up work tracked in
[issue #230](https://github.com/leynos/falcon-pachinko/issues/230). Current
recovery depends on rerunning failed jobs while the original artefact
survives.[^4] The initial shared release retains that recovery boundary.
Missing handoff artefacts stop publication until the later
[remote-copy recovery task](roadmap.md#31-admit-retained-artefacts-across-runs)
exists; only then may verified remote copies reconstruct the canonical set.

## 6. Adopt preparation for Lading

### Confirm Lading's observed baseline

The inspected baseline is `a6877a59f9d59afe0560cee92437edc29ac08c55`. Lading
itself is a pure Python setuptools package, version `0.4.0b1`, requiring Python
3.14 or later. It exposes the `lading` console command and depends on
`cuprum==0.2.0b2`. Its root Cargo manifest supports examples and validation
scenarios; Lading remains a pure Python distribution.[^5]

The active release builds a pure wheel and sdist, publishes through local
`uv publish --trusted-publishing always`, then attaches missing filenames to a
GitHub release. ADR-009 explicitly records that filename-based skipping does
not reconcile destination bytes, this path supplies no PEP 740 attestations,
and tag/package version validation remains a follow-up.[^6]

### Migrate Lading's stages

The actions named here are proposed and unavailable until implemented.

1. Introduce `validate-python-release` using Python package metadata. Do not use
   the example Cargo workspace version as Lading's release identity.
2. Keep the caller's Python 3.14 build and use `collect-python-dist` to retain
   exactly one pure wheel and one sdist with their inventory and producer
   receipt. Keep package-specific installation and CLI probes in unprivileged
   jobs. The unused platform-build workflow is not an adoption prerequisite.
3. Replace filename-only staging with `snapshot-python-release` and
   `stage-pypi-upload` after their byte-reconciliation contract passes
   acceptance. Checkpoint accepted files and evidence before publication.
   Retain the local `pypi` job on hosted Ubuntu and replace its `uv publish`
   invocation with a direct PyPA action invocation. Preserve environment and
   permission controls; run no build or package probe in that job.
4. Adopt `finalize-python-release` to verify canonical bytes and required
   provenance before publishing the GitHub release. Preserve the existing
   missing-input, duplicate-name, unreadable-path, and failed-upload refusals.
   Translate existing bounded diagnostics through `release-telemetry` if useful.

### Establish Lading's probes and acceptance

Existing CI exercises the same pure builder and requires an sdist alongside its
wheel. Existing uploader tests reject empty and duplicate inputs and failed
uploads. Add an installed-package probe outside the checkout: import Lading,
invoke `lading --help`, and exercise a caller-selected non-publishing command
against a fixture workspace. Use the retained wheel and repeat against a wheel
rebuilt from the retained sdist, without development dependencies.[^7]

Acceptance additionally requires tag/metadata mismatch refusal, matching bytes
at both destinations, valid provenance, and recovery from partial publication
without rebuilding the admitted candidate. A missing artefact or inconclusive
registry observation must prevent finalization.

### Preserve Lading's programme boundary

Keep the established prohibition on a final Lading release while its selected
Cuprum dependency remains a prerelease. This migration changes Lading's own
Python distribution pipeline; it does not implement its Rust publication
product.[^6]

Open draft PR #439, inspected at `824c42e0d9f8ee476498437a880ccfcc6244b0a5`,
proposes retained `.crate` candidates and crates.io publication in phase 6. Its
candidate commands and shared wrappers remain proposed. Align producer-receipt
vocabulary where useful, but retain distinct Python distribution and Rust
candidate contracts. Lading's self-publication must not depend on implementing
those new crate commands, and this adoption does not complete phase 6 tasks.[^8]

## 7. Recover a release without changing its identity

Start with the failed run's checkpoint receipt and immutable source commit.
Rerun failed publishing or finalization jobs; do not rebuild successful outputs
to retry an upload. The consuming attempt may differ from the producing
attempt. A whole-run failure does not invalidate already successful build and
probe jobs.

V1 retries remain subject to GitHub's rerun window and count limits. Once the
original run is no longer rerunnable, retained remote evidence alone does not
enable automatic continuation: the separate cross-run admission capability must
exist. The design records this boundary in
[§5.3](python-release-preparation-design.md#53-retry-and-retention-contract).

| Observation                                                              | Required response                                                                                                                                                                                           |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| One destination lacks a file and the other has accepted, verified bytes. | Recover that exact file and evidence; re-probe it where required, then fill the missing destination.                                                                                                        |
| Both destinations contain a filename with different hashes.              | Stop without replacement; report the conflict and retain the checkpoint.                                                                                                                                    |
| The index or asset listing is incomplete or unavailable.                 | Retry within the bounded policy, then report unknown state; never interpret it as absence.                                                                                                                  |
| A signature, source identity, or required subject fails verification.    | Stop; retain the failing observation for diagnosis. A new attestation cannot repair an unrelated old file.                                                                                                  |
| The retained Actions artefact expired.                                   | Stop in the initial stage release. After roadmap task 3.1.2, reconstruct exact bytes from verified remote copies where possible; otherwise stop. A new run also requires task 3.1.1.                        |
| A GitHub release is already public.                                      | Verify the complete GitHub inventory and return a read-only GitHub no-op, or fail. Do not append assets or replace files. Full release success still requires verified PyPI state and publication evidence. |
| A complete accepted public GitHub release exists, but PyPI lacks files.  | Reuse a read-only checkpoint and fill only the missing PyPI files; do not add new GitHub metadata or bundles.                                                                                               |
| A failed GitHub upload left an empty `starter` asset.                    | Stop for explicit draft cleanup; v1 does not delete or clobber the stub automatically.                                                                                                                      |
| All distribution uploads already exist.                                  | Verify inventory, hashes, source/evidence coverage, and publication evidence before reporting success.                                                                                                      |

Table 2: Recovery outcomes under the proposed contract.

Record only bounded identifiers, counts, phases, and timings through
`release-telemetry`. A failed summary must not change a release decision, and a
successful summary does not establish publication. Follow
[design §8](python-release-preparation-design.md#8-verification-obligations-and-open-gaps)
for acceptance evidence and [the roadmap](roadmap.md) for the implementation
status of each capability.

[^1]: [Package metadata and backend](https://github.com/leynos/falcon-pachinko/blob/97807054746dbff446860898b6dd989a50d0535a/pyproject.toml)
    and [local distribution builder](https://github.com/leynos/falcon-pachinko/blob/97807054746dbff446860898b6dd989a50d0535a/.github/actions/pure-python-wheel/action.yml).

[^2]: [Release workflow](https://github.com/leynos/falcon-pachinko/blob/97807054746dbff446860898b6dd989a50d0535a/.github/workflows/release.yml)
    and [verified-subject checks](https://github.com/leynos/falcon-pachinko/blob/97807054746dbff446860898b6dd989a50d0535a/scripts/release_provenance.py).

[^3]: [Archive and isolated-install tests](https://github.com/leynos/falcon-pachinko/blob/97807054746dbff446860898b6dd989a50d0535a/tests/test_release_archives.py).

[^4]: [Release guide and recovery limits](https://github.com/leynos/falcon-pachinko/blob/97807054746dbff446860898b6dd989a50d0535a/docs/release-workflow.md).

[^5]: [Python package configuration](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/pyproject.toml)
    and [repository layout](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/docs/repository-layout.md).

[^6]: [Active release workflow](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/.github/workflows/release.yml)
    and [ADR-009](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/docs/adrs/adr-0009-pypi-first-distribution-publication.md).

[^7]: [Pure distribution builder](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/.github/actions/pure-python-wheel/action.yml),
    [CI](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/.github/workflows/ci.yml),
    and [distribution uploader](https://github.com/leynos/lading/blob/a6877a59f9d59afe0560cee92437edc29ac08c55/scripts/release_wheel_upload.py).

[^8]: [PR #439](https://github.com/leynos/lading/pull/439)
    and its [inspected candidate design](https://github.com/leynos/lading/blob/824c42e0d9f8ee476498437a880ccfcc6244b0a5/docs/release-candidates-design.md).
