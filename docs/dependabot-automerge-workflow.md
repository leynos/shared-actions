# Dependabot auto-merge reusable workflow

This workflow enables GitHub auto-merge for eligible Dependabot pull requests.
It is designed to be called from other repositories via `workflow_call` and
uses a Cyclopts-based Python helper that reads `INPUT_*` environment variables.

## Eligibility rules

The helper script only enables auto-merge when all of the following are true:

- The pull request author is `dependabot[bot]` or `dependabot`.
- Every commit on the branch was written by Dependabot.
- The pull request is not marked as a draft.
- The required label (default `dependencies`) is present.

If any rule fails, the workflow logs an `automerge_status=skipped` entry with a
reason and exits successfully.

### Why commit authorship is checked as well as the author

Opening a pull request is not the same as writing what is in it. Checking only
the author answers "did Dependabot open this?" when the question that decides
whether review can be skipped is "is everything in it a dependency bump?".

Once Dependabot opens a pull request, anything anyone pushes to that branch
would otherwise merge under the same rule, unreviewed. That is not theoretical:
a workflow change reached a trunk this way on 2026-09-05, in a bump whose title
and author were Dependabot's throughout.

A branch carrying a commit Dependabot did not write skips with
`automerge_reason=foreign-commit:<sha>`, and the run logs a notice naming each
such commit and its author. The remedy is to open that change as its own pull
request with its own review, not to remove the check.

Two deliberate limits. A commit co-authored by Dependabot and a human counts as
the human's, since a check that merely looked for Dependabot among the authors
would wave it through. And a commit list the API does not return counts as
nothing rather than as foreign: a query change that stopped returning commits
would otherwise halt every consumer's automerge at once, which is a worse
failure than the one this prevents.

That second limit fails open, so it is made loud rather than left silent: when
the commit list cannot be read the run logs a warning saying the check did not
run and eligibility rested on the pull request's author alone. A protection
that disappears without saying so is the failure worth guarding against here,
since nothing else in the run would look different.

Pushing a fix onto a Dependabot branch has a second cost worth knowing. Once a
branch carries commits Dependabot did not write, Dependabot stops rebasing it
automatically, so keeping it current against the base branch becomes a manual
job. `@dependabot recreate` still works, but it rebuilds the branch from
scratch and discards everything pushed onto it, so it is a way of abandoning
the manual edits rather than a way of keeping them.

### Reading the whole branch, not the first page of it

A GraphQL connection read to its page size and no further looks complete: the
commits come back, the check runs, and anything past the limit is never seen.
The helper therefore follows the commit connection to its end rather than
reading one page, up to a ceiling of 50 pages, and reports a branch longer than
that as unreadable rather than following pages indefinitely.

The credit list on a single commit is treated differently from the commit list
as a whole. Where a commit's authors come back truncated, that commit is
reported as foreign, with `an unread co-author` named in its place. The two
cases are not symmetrical on purpose: an absent commit list is a query fault
that would stop every consumer at once, while a visible commit that could not
be read to the end is a property of that commit, and a partial credit list
certifies nothing.

### Withdrawing a request that was already armed

Declining to arm auto-merge does not help when it is armed already. GitHub
keeps an auto-merge request alive across a push, so a request armed while the
branch was still Dependabot's would merge the commit that made it foreign as
soon as the required checks passed — the exact outcome the check exists to
prevent.

So a run that finds a foreign commit on a branch with auto-merge armed cancels
the request, logs a notice saying it did so, and reports
`automerge_status=cancelled` with the usual `foreign-commit:<sha>` reason. The
separate status is deliberate: that run changed the pull request rather than
merely declining to act on it. Auto-merge is left alone on branches that are
skipped for any other reason.

The eligibility decision is taken again after the merge-state retry. That retry
refetches the pull request, so it also refetches who wrote the commits, and a
push landing inside the retry window is visible in the refreshed snapshot and
nowhere else.

### Counting the outcome

Every run logs `automerge_commit_audit=` with one of three fixed words: `clean`
when every commit was read and every one was Dependabot's, `foreign` when at
least one was not, and `unreadable` when the check could not run. The value
carries no commit identifier, so it stays countable across repositories without
becoming high-cardinality.

Note: The helper reads `DEPENDABOT_LOGINS` (defined in
`workflow_scripts/dependabot_automerge.py`) to support both author login
variants across platforms.

## Merge-state behaviour

After author/draft/label checks pass, the helper evaluates GitHub merge state:

- `BLOCKED` arms auto-merge. This is the primary path: required status checks
  are still pending (or other required rules are unsatisfied), so GitHub merges
  the PR automatically once they pass.
- `CLEAN`, `HAS_HOOKS`, and `UNSTABLE` merge the PR directly. GitHub rejects
  `enablePullRequestAutoMerge` on an already-mergeable PR ("Pull request is in
  clean/unstable status"), so the helper performs the merge itself — matching
  what auto-merge would do, because all *required* rules are already satisfied.
- `DIRTY`, `BEHIND`, `MERGED`, and `CONFLICTING` are skipped.
- `UNKNOWN` mergeability is retried with backoff before a final decision.

## Prerequisite: required status checks

The target repository **must** protect its default branch with required status
checks (via a classic branch protection rule or a repository ruleset). Without
them, a freshly opened Dependabot PR is immediately mergeable while its CI is
still running (`UNSTABLE`), and merging it would bypass CI entirely. With
required checks configured, the PR stays `BLOCKED` until CI passes, auto-merge
can be armed, and GitHub only merges when the required checks succeed.

Auto-merge must also be enabled in the repository settings (**Settings →
General → Allow auto-merge**).

## Required permissions

The calling workflow must grant at least:

- `contents: write`
- `pull-requests: write`
- `checks: read`
- `statuses: read`
- `id-token: write` (required for GitHub OpenID Connect (OIDC) reusable workflow
  introspection)

Job-level permissions in the caller are authoritative and cannot be elevated by
this reusable workflow.

## Usage

```yaml
name: dependabot-automerge

# Uses pull_request_target to enable auto-merge with write permissions.
# Safe because the reusable workflow never checks out or executes PR code;
# it only reads event metadata and makes GitHub API calls.

on:
  pull_request_target:
    branches: [main]
    types: [opened, reopened, synchronize, labeled, ready_for_review]
  workflow_dispatch:
    inputs:
      pull-request-number:
        type: number
        required: true

jobs:
  automerge:
    permissions:
      contents: write
      pull-requests: write
      checks: read
      statuses: read
      # Needed for reusable workflow introspection via GitHub OpenID Connect (OIDC):
      # the called workflow uses an OIDC token to read `job_workflow_ref`/`job_workflow_sha`,
      # so it can checkout the *reusable workflow repo* (leynos/shared-actions) at the exact
      # pinned commit, rather than accidentally resolving to the caller repo via `github.workflow_*`.
      # The token is not used for any external cloud auth.
      id-token: write
    # The caller can filter on dependabot[bot] to reduce noise; the reusable
    # workflow still validates eligibility via DEPENDABOT_LOGINS.
    if: ${{ github.event_name == 'workflow_dispatch' || github.actor == 'dependabot[bot]' }}
    uses: leynos/shared-actions/.github/workflows/dependabot-automerge.yml@9d4c046f2788decc264847622b830e2a4d35b91f
    with:
      pull-request-number: ${{ inputs.pull-request-number || github.event.pull_request.number }}
```

## Inputs

- `required-label` (string, default: `dependencies`): label required to enable
  auto-merge. Set to an empty string to disable the label requirement.
- `merge-method` (string, default: `squash`): one of `squash`, `merge`,
  `rebase`.
- `dry-run` (boolean, default: `false`): if `true`, no API calls are made; the
  workflow logs the decision and exits.
- `pull-request-number` (number, recommended): the pull request number. When
  calling this workflow via `workflow_call`, the event context is the caller's
  `workflow_call` payload, not the original `pull_request` event. Pass
  `${{ github.event.pull_request.number }}` explicitly to ensure the PR number
  is available. The fallback to event parsing is only reliable for direct
  `pull_request` triggers.
- `repository` (string, optional): override the `owner/repo` when the event
  payload or `GITHUB_REPOSITORY` are unavailable.

## Secrets

- `github-token` (optional): token with the required permissions. If omitted,
  the workflow uses `github.token` and warns on live runs. Pushes made with
  that token do not trigger other workflows. The next ordinary push can refresh
  coverage and build caches, but jobs that depend on each push will miss the
  merge. If every merge must trigger those jobs, pass a repository-scoped
  GitHub App installation token with the required permissions through
  `github-token`. Passing the default token explicitly suppresses the warning
  without changing push behaviour. Keep the existing baseline writer and its
  branch protection in place.

## Local validation

To exercise the workflow locally, run the act harness with the provided
fixture. The integration test in
`tests/workflows/test_dependabot_automerge_workflow.py` uses
`ACT_WORKFLOW_TESTS=1` and the `pull_request_dependabot.event.json` fixture in
`tests/workflows/fixtures/`.

## Notes

- Auto-merge must be enabled for the target repository. If the repo disables
  auto-merge, the workflow will fail with a clear error message.
- Branch protection rules still apply; auto-merge will wait for required checks
  to pass.
