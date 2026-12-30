# ADR 0013: Defer Paralegal qualification pending runner approval

**Status:** Proposed

**Date:** 2026-12-30

## Context and problem statement

The [Gauss trial](https://github.com/leynos/gauss/pull/368) stopped because
Paralegal replaces Cargo's compiler wrapper. A container on the managed host
would still bypass compiler admission. A runner label alone cannot establish
that the builder and every compiler process run within the agreed limits.

## Decision

Stop [#807](https://github.com/leynos/shared-actions/issues/807) at resource
preflight. Keep the candidate recipe separate from ordinary CI and retain the
existing compilers, checks, and runner placement. The runner owner must supply
an approved single-job VM and an independent resource profile before the first
build. Record any change to this decision in an addendum.

## Consequences

The [qualification record](../../containers/paralegal/README.md) tracks the
missing enforcement, fixture evidence and measurements. ViewKomment and Gauss
can each proceed independently once qualification succeeds. Neither pilot can
enrol on the basis of the resource snapshot or CI results here.
