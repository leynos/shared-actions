"""GraphQL documents shared by the snapshot and commit pagination reads."""

from __future__ import annotations

#: The commit connection, shared by the first query and the paging one so
#: the two cannot describe different shapes. ``totalCount`` on ``authors``
#: is what makes a truncated credit list visible.
COMMITS_FRAGMENT = """
      commits(first: $commitPageSize, after: $commitCursor) {
        totalCount
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          commit {
            oid
            authors(first: $authorPageSize) {
              totalCount
              nodes {
                user {
                  login
                }
              }
            }
          }
        }
      }
"""


PULL_REQUEST_QUERY = (
    """
query PullRequestInfo(
  $owner: String!
  $name: String!
  $number: Int!
  $commitPageSize: Int!
  $authorPageSize: Int!
  $commitCursor: String
) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      id
      number
      headRefOid
      isDraft
      mergeStateStatus
      mergeable
      author {
        login
      }
      labels(first: 100) {
        nodes {
          name
        }
      }
      autoMergeRequest {
        enabledAt
        mergeMethod
      }
"""
    + COMMITS_FRAGMENT
    + """
    }
  }
}
"""
)

COMMITS_PAGE_QUERY = (
    """
query PullRequestCommits(
  $owner: String!
  $name: String!
  $number: Int!
  $commitPageSize: Int!
  $authorPageSize: Int!
  $commitCursor: String
) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
"""
    + COMMITS_FRAGMENT
    + """
    }
  }
}
"""
)

# Both mutations name the head the audit read. A push can land between
# the audit and the mutation, and without `expectedHeadOid` GitHub makes
# no head-match check, so the request would be armed on, or the merge
# performed against, a head nobody looked at.
ENABLE_AUTOMERGE_MUTATION = """
mutation EnableAutomerge(
  $pullRequestId: ID!
  $mergeMethod: PullRequestMergeMethod!
  $expectedHeadOid: GitObjectID!
) {
  enablePullRequestAutoMerge(
    input: {
      pullRequestId: $pullRequestId
      mergeMethod: $mergeMethod
      expectedHeadOid: $expectedHeadOid
    }
  ) {
    pullRequest {
      number
    }
  }
}
"""

DISABLE_AUTOMERGE_MUTATION = """
mutation DisableAutomerge($pullRequestId: ID!) {
  disablePullRequestAutoMerge(input: {pullRequestId: $pullRequestId}) {
    pullRequest {
      number
    }
  }
}
"""

MERGE_PULL_REQUEST_MUTATION = """
mutation MergePullRequest(
  $pullRequestId: ID!
  $mergeMethod: PullRequestMergeMethod!
  $expectedHeadOid: GitObjectID!
) {
  mergePullRequest(
    input: {
      pullRequestId: $pullRequestId
      mergeMethod: $mergeMethod
      expectedHeadOid: $expectedHeadOid
    }
  ) {
    pullRequest {
      number
      merged
    }
  }
}
"""
