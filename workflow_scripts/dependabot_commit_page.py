"""Translate the commit connection into policy records."""

from __future__ import annotations

import typing as typ

if __package__:
    from .dependabot_commit_audit import UNKNOWN_AUTHOR, UNKNOWN_OID, CommitRecord
else:
    from dependabot_commit_audit import UNKNOWN_AUTHOR, UNKNOWN_OID, CommitRecord

if typ.TYPE_CHECKING:
    if __package__:
        from .graphql_client import JsonValue
    else:
        from graphql_client import (  # type: ignore[import-not-found,no-redef]
            JsonValue,
        )


#: How many commits and credited authors one page of the query asks for.
#: Both connections are paged or checked for truncation, because a
#: connection read to its limit and no further is how a foreign commit
#: slips past a check that looks complete.
COMMIT_PAGE_SIZE: typ.Final[int] = 100
AUTHOR_PAGE_SIZE: typ.Final[int] = 100

#: Ceiling on commit pages. Fifty pages is 5,000 commits, far beyond any
#: real dependency branch; stopping there bounds the work rather than
#: trusting a cursor to terminate, and the branch is reported unreadable.
MAX_COMMIT_PAGES: typ.Final[int] = 50


class CommitPage(typ.NamedTuple):
    """One page of a branch's commits, and where the next one starts.

    Attributes
    ----------
    records : tuple[CommitRecord, ...]
        The commits on this page.
    next_cursor : str or None
        The cursor for the following page, or None at the end.
    """

    records: tuple[CommitRecord, ...]
    next_cursor: str | None


def commit_authors(commit: dict[str, JsonValue]) -> tuple[tuple[str, ...], bool]:
    """Return the logins credited on one commit, and whether that is all.

    A commit whose credit list is missing, malformed or empty yields one
    :data:`UNKNOWN_AUTHOR` rather than no authors at all. The difference
    decides the commit: an empty tuple has no login outside
    :data:`DEPENDABOT_LOGINS`, so the rule would find nothing to object
    to and certify a commit it has no evidence about. The whole point of
    the check is evidence, and absence of evidence is not evidence of
    Dependabot.

    Parameters
    ----------
    commit : dict
        The commit node from the GraphQL query.

    Returns
    -------
    tuple[tuple[str, ...], bool]
        The credited logins, and whether the connection returned every
        one. Completeness requires ``totalCount`` to be an integer equal
        to the number of nodes: above it, the credit list was cut off at
        the page size; absent or otherwise disagreeing, the connection
        is not evidence of anything and is refused.

    Examples
    --------
    >>> commit_authors({"authors": {"totalCount": 0, "nodes": []}})
    (('an unnamed author',), True)
    """
    match commit.get("authors"):
        case {"nodes": list() as nodes} as authors:
            logins = [_login_of(node) for node in nodes] or [UNKNOWN_AUTHOR]
            return tuple(logins), _count_accounts_for(authors.get("totalCount"), nodes)
        case _:
            return (UNKNOWN_AUTHOR,), True


def _count_accounts_for(total: JsonValue, nodes: list[JsonValue]) -> bool:
    """Return whether ``totalCount`` accounts for exactly these nodes.

    Fails closed on anything else. A count above the nodes is the paged
    case the caller exists to catch, but a count that is absent,
    fractional, boolean, or *below* the nodes is not evidence of a short
    list either: it is a connection whose own arithmetic disagrees with
    itself, and a certificate cannot rest on that. Booleans are excluded
    explicitly because ``True`` is an ``int`` in Python and would
    otherwise certify a one-node list.

    The comparison is against the nodes rather than the credited logins,
    because a commit crediting nobody yields one placeholder login from
    an empty node list, and ``totalCount = 0`` describes that honestly.

    Parameters
    ----------
    total : JsonValue
        The connection's ``totalCount``, as GitHub returned it.
    nodes : list[JsonValue]
        The author nodes the connection returned.

    Returns
    -------
    bool
        True only when the count is an integer equal to the node count.

    Examples
    --------
    >>> _count_accounts_for(0, [])
    True
    >>> _count_accounts_for(None, [])
    False
    >>> _count_accounts_for(0, [{"user": {"login": "dependabot"}}])
    False
    """
    match total:
        case bool():
            # `True` is an `int` in Python, so this arm has to precede
            # the integer one or a one-node list would be certified by a
            # count of `True`.
            return False
        case int() as count:
            return count == len(nodes)
        case _:
            return False


def _login_of(node: JsonValue) -> str:
    """Return the login one author node credits.

    Parameters
    ----------
    node : JsonValue
        One node of the author connection.

    Returns
    -------
    str
        The login, or :data:`UNKNOWN_AUTHOR` where GitHub named none.
    """
    match node:
        case {"user": {"login": str() as login}} if login:
            return login
        case _:
            return UNKNOWN_AUTHOR


def commit_page(pull_request: dict[str, JsonValue]) -> CommitPage | None:
    """Translate one page of the GraphQL commit connection.

    This is the whole of the GitHub shape's reach into the eligibility
    rule: everything past it reads :class:`CommitRecord`. Keeping the two
    apart is what lets the rule be stated and exercised without a GraphQL
    response, and what stops a schema change from quietly meaning a
    different rule.

    Parameters
    ----------
    pull_request : dict
        The pull request node from the GraphQL query.

    Returns
    -------
    CommitPage or None
        The commits on this page and the cursor for the next, or None
        when the response carried no commit list at all.
    """
    match pull_request.get("commits"):
        case {"nodes": list() as nodes} as commits:
            records = [
                record for node in nodes if (record := _commit_record(node)) is not None
            ]
            return CommitPage(records=tuple(records), next_cursor=next_cursor(commits))
        case _:
            return None


def _commit_record(node: JsonValue) -> CommitRecord | None:
    """Translate one node of the commit connection.

    Parameters
    ----------
    node : JsonValue
        One node of the commit connection.

    Returns
    -------
    CommitRecord or None
        The commit, or None where the node carried no commit at all.
    """
    match node:
        case {"commit": dict() as commit}:
            authors, complete = commit_authors(commit)
            oid = commit.get("oid")
            return CommitRecord(
                oid=oid if isinstance(oid, str) else UNKNOWN_OID,
                authors=authors,
                authors_complete=complete,
            )
        case _:
            return None


def next_cursor(commits: dict[str, JsonValue]) -> str | None:
    """Return the cursor for the next commit page, or None at the end.

    Parameters
    ----------
    commits : dict
        The commit connection from the GraphQL query.

    Returns
    -------
    str or None
        The end cursor when another page follows.
    """
    page_info = commits.get("pageInfo")
    if not isinstance(page_info, dict) or page_info.get("hasNextPage") is not True:
        return None
    cursor = page_info.get("endCursor")
    return cursor if isinstance(cursor, str) and cursor else None
