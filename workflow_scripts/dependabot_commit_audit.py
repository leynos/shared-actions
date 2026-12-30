"""Judge commit authorship using complete credit lists supplied by the caller."""

from __future__ import annotations

import enum
import typing as typ


class DependabotLogin(enum.StrEnum):
    """Supported Dependabot author login variants.

    Attributes
    ----------
    BOT : DependabotLogin
        The canonical Dependabot bot login (``dependabot[bot]``).
    LEGACY : DependabotLogin
        The legacy Dependabot login (``dependabot``).
    """

    BOT = "dependabot[bot]"
    LEGACY = "dependabot"


DEPENDABOT_LOGINS: frozenset[str] = frozenset(login.value for login in DependabotLogin)

#: Stands in for a commit author GitHub did not name, so a message can
#: still identify the commit.
UNKNOWN_AUTHOR: typ.Final[str] = "an unnamed author"

#: Stands in for a commit node whose API identifier is absent or malformed.
UNKNOWN_OID: typ.Final[str] = "unknown-oid"

#: Stands in for the authors of a commit whose credit list came back
#: truncated. Such a commit cannot be certified as Dependabot's, so it is
#: reported as foreign rather than waved through.
UNREAD_CO_AUTHOR: typ.Final[str] = "an unread co-author"


class CommitRecord(typ.NamedTuple):
    """One commit on the branch, in terms the eligibility rule uses.

    The GraphQL shape stops here. Everything downstream reads a commit as
    an identifier and the logins credited on it, so the rule can be stated
    and tested without a GitHub response in the way.

    Attributes
    ----------
    oid : str
        The commit SHA, or :data:`UNKNOWN_OID` if GitHub returned no string.
    authors : tuple[str, ...]
        The logins credited on the commit, with :data:`UNKNOWN_AUTHOR` for
        any GitHub did not name.
    authors_complete : bool
        Whether every credited author was returned. A truncated list
        cannot certify the commit as Dependabot's.
    """

    oid: str
    authors: tuple[str, ...]
    authors_complete: bool = True


class CommitAudit(typ.NamedTuple):
    """The outcome of reading a branch's commit authorship.

    Attributes
    ----------
    readable : bool
        Whether the API returned a commit list at all.
    foreign : tuple[ForeignCommit, ...]
        Commits Dependabot did not write.
    pages : int
        Commit pages fetched. Zero when the list could not be read.
    commits : int
        Commits judged across those pages.
    """

    readable: bool
    foreign: tuple[ForeignCommit, ...]
    pages: int = 0
    commits: int = 0


class ForeignCommit(typ.NamedTuple):
    """A commit on the branch that Dependabot did not write.

    Attributes
    ----------
    oid : str
        The commit SHA, or :data:`UNKNOWN_OID` if GitHub returned no string.
    author : str
        The author's login, :data:`UNKNOWN_AUTHOR` when the API names no
        author, or :data:`UNREAD_CO_AUTHOR` when the credit list is truncated.
    """

    oid: str
    author: str

    def __str__(self) -> str:
        """Return a short description naming the commit and its author.

        Returns
        -------
        str
            ``<short sha> by <author>``.
        """
        short_oid = self.oid if self.oid == UNKNOWN_OID else self.oid[:8]
        return f"{short_oid} by {self.author}"


def foreign_commits(records: typ.Sequence[CommitRecord]) -> tuple[ForeignCommit, ...]:
    """Apply the eligibility rule to commits already in domain terms.

    The rule: a commit must credit at least one author, every login
    credited on it must be Dependabot's, and the whole credit list must
    have been read. A commit whose authors
    came back truncated is reported foreign rather than waved through,
    because the check exists to certify the branch and a partial list
    certifies nothing. In contrast, ``audit_whole_branch`` reports an
    unreadable result when a GraphQL page carries no commit list or the
    branch cannot be read to its end.

    Parameters
    ----------
    records : typ.Sequence[CommitRecord]
        The branch's commits.

    Returns
    -------
    tuple[ForeignCommit, ...]
        One entry per commit that fails the rule, in branch order.
    """
    judged = (_judge(record) for record in records)
    return tuple(commit for commit in judged if commit is not None)


def _judge(record: CommitRecord) -> ForeignCommit | None:
    """Return why one commit fails the rule, or None where it passes.

    Three ways to fail, and each names a different author in the notice a
    maintainer reads, which is why they are distinguished rather than
    collapsed into one.

    Parameters
    ----------
    record : CommitRecord
        The commit to judge.

    Returns
    -------
    ForeignCommit or None
        The failure, or None when the commit is Dependabot's and wholly
        read.

    Examples
    --------
    >>> _judge(CommitRecord(oid="abc", authors=("dependabot[bot]",))) is None
    True
    """
    if not record.authors:
        # No credited author is no evidence, and the rule certifies on
        # evidence. An empty tuple has no login outside DEPENDABOT_LOGINS,
        # so a rule that only looked for outsiders would pass a commit it
        # knows nothing about.
        return ForeignCommit(oid=record.oid, author=UNKNOWN_AUTHOR)
    outside = [name for name in record.authors if name not in DEPENDABOT_LOGINS]
    if outside:
        return ForeignCommit(oid=record.oid, author=outside[0])
    if not record.authors_complete:
        return ForeignCommit(oid=record.oid, author=UNREAD_CO_AUTHOR)
    return None
