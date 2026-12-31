# ADR 0013. Keep Python publishing authority in the package repository

**Status** Proposed for
[roadmap task 1.1.1](../roadmap.md#11-settle-the-extraction-boundary).

## Context

[Issue #527](https://github.com/leynos/shared-actions/issues/527) asks how to
resume a partial release without replacing a wheel. Two builds of the same
source can produce different bytes under the same filename. Skipping a name
already present on PyPI can therefore publish a different wheel on GitHub from
the one users install. A safe retry needs both a record of the selected bytes
and an opportunity to test them before either destination changes.

## Proposed decision

Adopt the seven [stage contracts](../python-release-preparation-design.md) for
releases to both PyPI and GitHub. Keep the existing `release-to-pypi-uv` build
and publish interface unchanged.

1. The package repository defines the expected inventory, builds it and
   attests the output. Shared validation binds the tag and project to the
   source revision. Collection checks the actual archives against that
   inventory, including emitted metadata and duplicate filenames.
2. A read-only snapshot reconciles destination observations and verified
   producer evidence. Select one digest per filename. Stop on contradictory
   hashes or untrusted provenance. The package runs its own probes against
   those exact files without release credentials.
3. Only after the probes pass may a separate checkpoint job write missing
   files, the manifest and original evidence to a GitHub draft. Never replace a
   conflicting asset. Keep the checkpoint across failed uploads.
4. Stage only missing files from the verified checkpoint. The package's
   protected workflow invokes `pypa/gh-action-pypi-publish` directly when that
   set is non-empty. Only that publishing job needs PyPI identity authority. No
   shared preparation action receives a publishing token.
5. Finalization checks both inventories, digests and evidence again before
   making the draft public. A verified complete public release is a no-op. Any
   discrepancy on a public release stops the run for investigation. Telemetry
   reports the outcome without changing it.

## Consequences

If PyPI accepts one wheel before an interruption, a retry verifies that wheel
against the checkpoint and stages the remaining files. A mismatch blocks
publication even if every filename is present. Serialize writers per release
and restrict draft access because the final reread and publication are separate
operations.

GitHub-only callers can adopt preparation and retain their own release steps.
Defer reusable workflows, native build matrices, automatic migration of
existing publishers and any change to historical signer policy.
[Issue #276](https://github.com/leynos/shared-actions/issues/276) can supply a
caller-selected build tool independently of this contract.

Acceptance of this proposal would settle the boundary only. Keep #527 open
through implementation and verification against the
[adoption examples](../python-release-adoption-guide.md).
