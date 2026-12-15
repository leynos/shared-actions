#!/usr/bin/env bash

# act-only sentinel for the mutmut act lane. Run from the reusable workflow's
# setup hook after the prerequisite installs, it reports what those installs
# exposed to a later step and then stops the job before any mutant is
# enumerated, so the act run stays bounded. It is never used on a hosted
# runner; only .github/workflows/test-mutation-mutmut.yml references it.
#
# The output lines are the contract the act test asserts:
#   makeutil-version:<version or absent>
#   mutmut-import:<version or absent>
#   pythonpath-has-library:<yes or no>
#   act-test-stop-before-mutation
#
# The act runner image already carries makeutil, so its presence is not a
# useful signal; the distinguishing signal for prepare-environment is whether
# PYTHONPATH carries the prepared library the workflow staged.

set -euo pipefail

if version="$(makeutil --version 2>/dev/null)"; then
  # `makeutil --version` prints "makeutil <version>"; keep just the version.
  printf '%s\n' "makeutil-version:${version##* }"
else
  printf '%s\n' "makeutil-version:absent"
fi

if import_version="$(python -c 'import mutmut; print(mutmut.__version__)' 2>/dev/null)"; then
  printf '%s\n' "mutmut-import:${import_version}"
else
  printf '%s\n' "mutmut-import:absent"
fi

case "${PYTHONPATH:-}" in
  *mutation-libraries*) printf '%s\n' "pythonpath-has-library:yes" ;;
  *) printf '%s\n' "pythonpath-has-library:no" ;;
esac

printf '%s\n' act-test-stop-before-mutation
exit 73
