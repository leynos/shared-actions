#!/usr/bin/env bash
# Keep restored or checked-out files. Recover missing baselines from the
# measured revision, bootstrapping only after confirming absence.
set -euo pipefail
for file in "$GC_RUST_FILE" "$GC_PYTHON_FILE"; do
  if [ ! -f "$file" ]; then
    mkdir -p "$(dirname "$file")"
    # The API wants a repository-relative path: strip the workspace
    # prefix a caller may have put on an absolute baseline path.
    relative="${file#"${GITHUB_WORKSPACE}"/}"
    relative="${relative#./}"
    encoded="$(python3 -c 'import sys, urllib.parse as u; print(u.quote(sys.argv[1], safe="/"))' "$relative")"
    # Zero only when the file is established to be absent (404). Any
    # other failure (network, rate limit, server) fails the job rather
    # than letting a lower figure become the baseline.
    status="$(curl --silent --show-error --location \
      --header "Authorization: Bearer ${GH_TOKEN}" \
      --header 'Accept: application/vnd.github.raw+json' \
      --output "$file" --write-out '%{http_code}' \
      "${GITHUB_API_URL}/repos/${GITHUB_REPOSITORY}/contents/${encoded}?ref=${GITHUB_SHA}")" || status=000
    case "$status" in
      200)
        # The ratchet reads an unparsable baseline as 0, so a
        # malformed committed file would silently lower the baseline.
        if ! python3 -c 'import math, sys; v = float(open(sys.argv[1]).read().strip()); sys.exit(0 if math.isfinite(v) and 0 <= v <= 100 else 1)' "$file" 2>/dev/null; then
          rm -f -- "$file"
          echo "::error title=${1}::the committed ${file} is not a coverage percentage between 0 and 100; refusing to start from 0"
          exit 1
        fi
        echo "::notice title=${1}::no restored baseline for ${file}; using the committed file"
        ;;
      404)
        # A 404 is also what an unreadable repository answers, so
        # confirm the commit itself is readable before calling the
        # file absent.
        if ! curl --fail --silent --show-error --location --output /dev/null \
             --header "Authorization: Bearer ${GH_TOKEN}" \
             "${GITHUB_API_URL}/repos/${GITHUB_REPOSITORY}/commits/${GITHUB_SHA}"; then
          rm -f -- "$file"
          echo "::error title=${1}::cannot read ${GITHUB_REPOSITORY}@${GITHUB_SHA} to confirm ${file} is absent; refusing to start from 0"
          exit 1
        fi
        echo 0 > "$file"
        echo "::notice title=${1}::no restored baseline for ${file} and none committed; starting at 0"
        ;;
      *)
        rm -f -- "$file"
        echo "::error title=${1}::could not read the committed ${file} (HTTP ${status}); refusing to start from 0"
        exit 1
        ;;
    esac
  fi
done
