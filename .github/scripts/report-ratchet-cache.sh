#!/usr/bin/env bash
# Emit bounded restore and save outcomes for either coverage action.
set -euo pipefail
restore_outcome='disabled'
save_outcome='disabled'
if [[ "$GC_WITH_RATCHET" == 'true' ]]; then
  case "$GC_RESTORE_STEP_OUTCOME" in
    success)
      case "$GC_RESTORE_CACHE_HIT" in
        true) restore_outcome='hit' ;;
        false|'') restore_outcome='miss' ;;
        *) restore_outcome='error' ;;
      esac
      ;;
    # 'disabled' is reserved for with-ratchet being off. The step's
    # own condition carries an implicit success(), so an earlier
    # failure skips it while the cache was still enabled; calling that
    # 'disabled' would misreport a configured cache as switched off.
    skipped) restore_outcome='skipped' ;;
    *) restore_outcome='error' ;;
  esac
  case "$GC_SAVE_STEP_OUTCOME" in
    success) save_outcome='saved' ;;
    skipped) save_outcome='skipped' ;;
    *) save_outcome='error' ;;
  esac
fi

# One stable line per outcome, in a fixed `name=value` shape a log
# scraper can match without parsing the notice. The name is fixed and
# the value comes from the closed vocabularies above, so the pair stays
# low cardinality; no key, path, or run identifier appears.
printf 'metric ratchet-cache.restore=%s\n' "$restore_outcome"
printf 'metric ratchet-cache.save=%s\n' "$save_outcome"
printf '::notice title=%s ratchet cache::restore=%s save=%s\n' "$1" \
  "$restore_outcome" "$save_outcome"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '%s\n' \
    "### $1 ratchet cache" \
    "- baseline restore: $restore_outcome" \
    "- baseline save: $save_outcome" >> "$GITHUB_STEP_SUMMARY"
fi
