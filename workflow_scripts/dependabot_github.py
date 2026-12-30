#!/usr/bin/env -S uv run python
"""Reads one pull request out of GitHub, in the shape the rule needs.

The GitHub boundary of the automerge script. Everything here turns a
GraphQL response into values: the pull request's author, its labels, its
merge state, and the audit over every commit on its branch. The
eligibility rule lives in ``dependabot_commit_audit`` and the verdict in
``dependabot_decision``, neither of which touches a network.

The call made against GitHub is a required parameter rather than a
module attribute. This module therefore names no client of its own, and
a caller supplies the one it wants instead of every caller in the
process sharing whichever was patched last.

Separated from ``dependabot_automerge`` so the transport and the
workflow's own orchestration are read apart.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import enum
import typing as typ

if __package__:
    from .dependabot_commit_audit import CommitAudit, foreign_commits
    from .dependabot_commit_page import (
        AUTHOR_PAGE_SIZE,
        COMMIT_PAGE_SIZE,
        MAX_COMMIT_PAGES,
        commit_page,
    )
    from .dependabot_decision import MergeMethod, PullRequestContext
    from .dependabot_merge_state import (
        MergeReadiness,
        Rejection,
    )
    from .dependabot_queries import COMMITS_PAGE_QUERY, PULL_REQUEST_QUERY
    from .graphql_client import JsonValue
    from .output import fail
else:
    from dependabot_commit_audit import CommitAudit, foreign_commits
    from dependabot_commit_page import (  # type: ignore[import-not-found,no-redef]
        AUTHOR_PAGE_SIZE,
        COMMIT_PAGE_SIZE,
        MAX_COMMIT_PAGES,
        commit_page,
    )
    from dependabot_decision import (  # type: ignore[import-not-found,no-redef]
        MergeMethod,
        PullRequestContext,
    )
    from dependabot_merge_state import (  # type: ignore[import-not-found,no-redef]
        MergeReadiness,
        Rejection,
    )
    from dependabot_queries import (  # type: ignore[import-not-found,no-redef]
        COMMITS_PAGE_QUERY,
        PULL_REQUEST_QUERY,
    )
    from graphql_client import JsonValue  # type: ignore[import-not-found,no-redef]
    from output import fail  # type: ignore[import-not-found,no-redef]

#: The one call this module makes against GitHub. Named so it can be
#: supplied rather than reached for.
type GraphQLQuery = cabc.Callable[
    [str, str, dict[str, JsonValue]], dict[str, JsonValue]
]


class MergeStateStatus(enum.StrEnum):
    """Supported merge state statuses from GitHub GraphQL."""

    BEHIND = "BEHIND"
    BLOCKED = "BLOCKED"
    CLEAN = "CLEAN"
    DIRTY = "DIRTY"
    DRAFT = "DRAFT"
    HAS_HOOKS = "HAS_HOOKS"
    MERGED = "MERGED"
    UNKNOWN = "UNKNOWN"
    UNSTABLE = "UNSTABLE"


class MergeableState(enum.StrEnum):
    """Supported mergeable states from GitHub GraphQL."""

    CONFLICTING = "CONFLICTING"
    MERGEABLE = "MERGEABLE"
    UNKNOWN = "UNKNOWN"


@dataclasses.dataclass(frozen=True, slots=True)
class GitHubSnapshot(PullRequestContext):
    """Keep mutation bindings and reporting fields outside eligibility policy."""

    node_id: str | None = None
    head_oid: str | None = None
    merge_state_status: MergeStateStatus = MergeStateStatus.UNKNOWN
    mergeable_state: MergeableState = MergeableState.UNKNOWN

    def readiness(self) -> MergeReadiness:
        """Map the two independently reported GitHub states into policy inputs.

        Returns
        -------
        MergeReadiness
            Conflict, branch condition and whether the checks are conclusive.
        """
        state = self.merge_state_status
        return MergeReadiness(
            conflict=self.mergeable_state is MergeableState.CONFLICTING,
            rejection={
                MergeStateStatus.DIRTY: Rejection.UNMERGEABLE,
                MergeStateStatus.BEHIND: Rejection.OUTDATED,
                MergeStateStatus.MERGED: Rejection.INTEGRATED,
            }.get(state),
            ready=state
            in {
                MergeStateStatus.CLEAN,
                MergeStateStatus.HAS_HOOKS,
                MergeStateStatus.UNSTABLE,
            },
            pending=state is MergeStateStatus.UNKNOWN
            or self.mergeable_state is MergeableState.UNKNOWN,
        )


def extract_author_login(pull_request: dict[str, JsonValue]) -> str:
    """Return the pull request's author login.

    A deleted account, or a response shaped otherwise, yields the empty
    string rather than raising: the caller compares the login against
    Dependabot's, and an absent author is simply not Dependabot.

    Parameters
    ----------
    pull_request : dict[str, JsonValue]
        The pull request node as GraphQL returned it.

    Returns
    -------
    str
        The login, or the empty string when the response carries none.
    """
    match pull_request.get("author"):
        case {"login": str() as login}:
            return login
        case _:
            return ""


def extract_labels(pull_request: dict[str, JsonValue]) -> tuple[str, ...]:
    """Return the pull request's label names.

    A node without a name is skipped rather than refused, since one
    malformed entry in a connection says nothing about the labels beside
    it, and the caller only asks whether a required label is present.

    Parameters
    ----------
    pull_request : dict[str, JsonValue]
        The pull request node as GraphQL returned it.

    Returns
    -------
    tuple[str, ...]
        The label names, empty when the response carries none.
    """
    match pull_request.get("labels"):
        case {"nodes": list() as nodes}:
            return tuple(
                name
                for node in nodes
                if isinstance(node, dict) and isinstance(name := node.get("name"), str)
            )
        case _:
            return ()


def _normalize_enum(value: JsonValue | None) -> str | None:
    """Return a GraphQL enum value in uppercase, or None.

    Parameters
    ----------
    value : JsonValue or None
        The field as GraphQL returned it.

    Returns
    -------
    str or None
        The normalized name, or None when the field is absent, is not a
        string, or is blank.
    """
    match value:
        case str() as text:
            return text.strip().upper() or None
        case _:
            return None


def _extract_enum[EnumT](
    data: dict[str, JsonValue],
    field: str,
    enum_type: type[EnumT],
    default: EnumT,
) -> EnumT:
    """Extract and validate an enum field from GraphQL data."""
    normalized = _normalize_enum(data.get(field))
    if normalized is None:
        return default
    try:
        return enum_type(normalized)
    except ValueError:
        return default


class PullRequestRef(typ.NamedTuple):
    """Where a pull request lives, as every query here needs it.

    The three travel together through the fetch and paging path, so they
    travel as one value rather than as three parameters repeated at each
    call.

    Attributes
    ----------
    owner : str
        The repository owner.
    repo : str
        The repository name.
    number : int
        The pull request number.
    """

    owner: str
    repo: str
    number: int

    def __str__(self) -> str:
        """Return ``owner/repo#number``.

        Returns
        -------
        str
            The pull request's location, for a message.
        """
        return f"{self.owner}/{self.repo}#{self.number}"


def commit_variables(ref: PullRequestRef, cursor: str | None) -> dict[str, JsonValue]:
    """Build the variables both commit-bearing queries take.

    Parameters
    ----------
    ref : PullRequestRef
        The pull request to query.
    cursor : str or None
        Where to resume the commit connection, or None for the first page.

    Returns
    -------
    dict
        The GraphQL variables.
    """
    return {
        "owner": ref.owner,
        "name": ref.repo,
        "number": ref.number,
        "commitPageSize": COMMIT_PAGE_SIZE,
        "authorPageSize": AUTHOR_PAGE_SIZE,
        "commitCursor": cursor,
    }


def pull_request_node(
    data: dict[str, JsonValue], ref: PullRequestRef
) -> dict[str, JsonValue]:
    """Unwrap the pull request node, failing when it is absent.

    Parameters
    ----------
    data : dict
        A GraphQL response body.
    ref : PullRequestRef
        The pull request that was queried, for the failure message.

    Returns
    -------
    dict
        The pull request node.
    """
    match data:
        case {"repository": {"pullRequest": dict() as pull_request}}:
            return pull_request
        case _:
            # `fail` is NoReturn; returning it is what tells the linter
            # so, since the conditional import leaves that annotation out
            # of reach here.
            return fail(f"Pull request {ref} was not found.")


def audit_whole_branch(
    token: str,
    ref: PullRequestRef,
    first_page: dict[str, JsonValue],
    *,
    query: GraphQLQuery,
) -> CommitAudit:
    """Audit every commit on the branch, not merely the first page.

    A connection read to its page size and no further looks complete: the
    nodes come back, the audit runs, and a commit past the limit is never
    seen. On a branch of more than :data:`COMMIT_PAGE_SIZE` commits that
    is a foreign commit certified as Dependabot's, so the pages are
    followed to the end.

    Parameters
    ----------
    token : str
        A GitHub token.
    ref : PullRequestRef
        The pull request being audited.
    first_page : dict
        The pull request node already fetched, carrying page one.
    query : GraphQLQuery
        The call used to read each further page. Required, and passed
        rather than reached for, so a caller that wants a different one
        supplies it instead of patching this module.

    Returns
    -------
    CommitAudit
        The audit over every commit, or an unreadable result when a page
        carried no commit list or the branch exceeded
        :data:`MAX_COMMIT_PAGES`.
    """
    page = commit_page(first_page)
    if page is None:
        return CommitAudit(readable=False, foreign=())
    records = list(page.records)
    cursor = page.next_cursor
    pages = 1
    while cursor is not None:
        if pages >= MAX_COMMIT_PAGES:
            return CommitAudit(readable=False, foreign=())
        data = query(
            token,
            COMMITS_PAGE_QUERY,
            commit_variables(ref, cursor),
        )
        node = pull_request_node(data, ref)
        page = commit_page(node)
        if page is None:
            return CommitAudit(readable=False, foreign=())
        records.extend(page.records)
        cursor = page.next_cursor
        pages += 1
    return CommitAudit(
        readable=True,
        foreign=foreign_commits(records),
        pages=pages,
        commits=len(records),
    )


def fetch_pull_request(
    token: str,
    ref: PullRequestRef,
    *,
    query: GraphQLQuery,
) -> GitHubSnapshot:
    """Fetch PR metadata from the GitHub GraphQL API.

    Parameters
    ----------
    token : str
        A GitHub token.
    ref : PullRequestRef
        The pull request to read, carrying its owner, repository and
        number together so the three cannot be passed out of order.
    query : GraphQLQuery
        The call used to read the pull request and each further commit
        page. Required, and passed rather than reached for.

    Returns
    -------
    PullRequestContext
        The pull request as the decision layer reads it.
    """
    data = query(token, PULL_REQUEST_QUERY, commit_variables(ref, None))
    pull_request = pull_request_node(data, ref)
    author_login = extract_author_login(pull_request)
    labels = extract_labels(pull_request)
    audit = audit_whole_branch(token, ref, pull_request, query=query)
    auto_merge_enabled = pull_request.get("autoMergeRequest") is not None
    node_id = pull_request.get("id")
    head_oid = pull_request.get("headRefOid")
    return GitHubSnapshot(
        number=ref.number,
        owner=ref.owner,
        repo=ref.repo,
        author=author_login,
        is_draft=bool(pull_request.get("isDraft", False)),
        labels=labels,
        node_id=node_id if isinstance(node_id, str) else None,
        head_oid=head_oid if isinstance(head_oid, str) else None,
        auto_merge_enabled=auto_merge_enabled,
        merge_state_status=_extract_enum(
            pull_request,
            "mergeStateStatus",
            MergeStateStatus,
            MergeStateStatus.UNKNOWN,
        ),
        mergeable_state=_extract_enum(
            pull_request,
            "mergeable",
            MergeableState,
            MergeableState.UNKNOWN,
        ),
        foreign_commits=audit.foreign,
        commits_readable=audit.readable,
        commit_pages_read=audit.pages,
        commits_audited=audit.commits,
    )


def merge_variables(pr: GitHubSnapshot, method: MergeMethod) -> dict[str, JsonValue]:
    """Bind a merge or arming operation to the head that passed the audit.

    Parameters
    ----------
    pr : GitHubSnapshot
        The audited branch and its mutation identifiers.
    method : MergeMethod
        The selected integration strategy.

    Returns
    -------
    dict
        GraphQL variables for a merge or an auto-merge request.
    """
    if not pr.node_id:
        fail("Pull request node ID missing from GitHub response.")
    if not pr.head_oid:
        fail(
            f"Pull request {pr.owner}/{pr.repo}#{pr.number} reported no head "
            f"commit, so the merge cannot be bound to the head the commit "
            f"audit read. Refusing to act on an unaudited head."
        )
    return {
        "pullRequestId": pr.node_id,
        "mergeMethod": method.name,
        "expectedHeadOid": pr.head_oid,
    }
