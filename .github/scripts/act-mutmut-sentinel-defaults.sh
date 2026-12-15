#!/usr/bin/env bash

# act-only sentinel for the mutmut act lane's default route. Run from the
# reusable workflow's setup hook when neither prerequisite input is set, it
# confirms the hook ran and stops the job before mutation. It is never used on
# a hosted runner; only .github/workflows/test-mutation-mutmut.yml references
# it. The act test asserts the marker below and, structurally, that neither
# prerequisite step ran.

set -euo pipefail

printf '%s\n' act-test-defaults-unchanged
# Non-zero like the install sentinel, so the job stops in the setup hook rather
# than enumerating mutants; the act test asserts this status.
exit 73
