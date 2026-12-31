# Changelog

## v1.0.0

- Initial version.

## v1.1.0

- Add `__auto__` default for `path` input and infer file name based on format.

## v1.2.0

- Cache CodeScene CLI using the version extracted from the installer script.

## v1.3.0

- Validate installer checksum before execution and reuse the downloaded script
  for version detection.

## v1.4.0

- Fail when `format` input is not `cobertura` or `lcov`.

## v1.4.1

- Improved error message when the coverage file is missing.
- Added restore keys to cache the CLI across minor versions.
- Removed redundant checksum validation before executing the installer.
- Reworded README reference to CHANGELOG.

## v1.4.2

- Fixed action load failure by removing unsupported `secrets` and `vars`
  references in `action.yml`.
- Documented required environment variables and caching usage in the README.
- Wrapped README lines to 80 columns for consistency.

## v1.4.5

- Shortened cache description line to avoid exceeding 80 columns.

## v1.5.0

- Added `access-token` and `installer-checksum` inputs, surfacing required
  variables in the UI.
- Documented the restore-keys caching pattern and expanded example usage in the
  README.

## v1.5.1

- Ensure `CS_ACCESS_TOKEN` and `CODESCENE_CLI_SHA256` environment variables are
  derived from the corresponding inputs. This prevents action load failures
  caused by unsupported `secrets` or `vars` expressions.

## v1.5.2

- Remove unsupported `env` block from the `runs` section.
- Export `CS_ACCESS_TOKEN` and `CODESCENE_CLI_SHA256` via a setup step.

## v1.5.3

- Treat empty `path` input the same as `__auto__` to avoid artefact upload
  failures.

## Unreleased

- Add a `mode` input (`upload` | `check`). CodeScene accepts `upload` only for
  branches the project analyses (typically `main`); the pull-request coverage
  gate is driven by `cs-coverage check`, which diffs the PR against its merge
  base. `check` requires the new `project-url` input (bound as
  `CS_PROJECT_URL`) and a `fetch-depth: 0` checkout, and requires LCOV files to
  end in `.info` because the CLI infers the format from the extension.
- Skip the changed-line coverage gate with a warning when a pull request
  targets a branch other than the repository default. CodeScene has no uploaded
  baseline for such stacked-pull-request merge bases, so the gate cannot
  produce an actionable result.
- Surface the changed-line gate's output when the CLI fails, while preserving
  its original exit status. Configuration failures also explain that the pull
  request base needs uploaded coverage.
- Replace the mutable installer script and `latest` default with a committed,
  checksum-verified manifest for CodeScene CLI 1.0.101 on Linux x64. The action
  now verifies the archive before safe extraction and verifies the installed
  logical/build version on both a cache hit and a fresh runner.
- Add byte-exact Slipcover 1.0.18 and 1.1.0 Cobertura parser fixtures that
  reproduce the `java.io.InputStreamReader.close` failure in 1.0.103.
- Do not pass `--verbose` to `cs-coverage check`, because it can expose
  Authorization request headers in logs while adding no required gate evidence.
- Scope CodeScene credentials to the upload and check processes instead of
  writing caller input to `GITHUB_ENV`; `install` no longer needs a token.
- Retain `installer-checksum` only to reject non-empty legacy values and direct
  callers to the manifest-checked `archive-checksum` input.
- Skip the secret-backed cold parser proof for untrusted fork pull requests.
- Pin every `actions/cache` reference to the v6.1.0 commit
  `55cc8345863c7cc4c66a329aec7e433d2d1c52a9` in place of the moving `v4` tag.
  The tag breaks the repository's SHA-pinning policy, and the older releases it
  can resolve to are not intercepted by a transparent runner cache, so their
  saves became wasted upload.

- Record a skipped upload: when `access-token` is empty in `upload` or `check`
  mode, a final step writes a `CodeScene upload skipped` notice annotation and
  a step-summary line saying no access token is configured (in `check` mode,
  that coverage was not checked), and succeeds. The CLI resolve, cache,
  install, verify and PATH steps are skipped too, so an unsupported runner or a
  failed download cannot fail the skip. Previously the upload and check steps
  were skipped silently. A present token behaves as before. Part of DF12-85.
- Report a rejected upload: `cs-coverage` 1.0.101 exits 0 when CodeScene has no
  project for the repository, so the step now raises a
  `CodeScene upload rejected` warning and a step-summary line, and still
  succeeds.
- Skip a coverage report that has no records with a `CodeScene upload skipped`
  notice, instead of failing on a repository with no code yet. A report whose
  records do not match the repository still fails.
- Retry interrupted CodeScene archive transfers up to three attempts. A digest
  mismatch or rejected redirect still fails immediately.
