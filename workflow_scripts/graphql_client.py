"""GitHub GraphQL API client with retry logic.

This module provides a simple GraphQL client for the GitHub API with
exponential backoff retry handling for transient failures.
"""

from __future__ import annotations

import json
import time
import typing as typ

import httpx
from tenacity import Retrying, retry_if_result, stop_after_attempt, wait_exponential

if typ.TYPE_CHECKING:
    import collections.abc as cabc

if __package__:
    from .output import fail
else:
    from output import fail  # type: ignore[import-not-found,no-redef]

GRAPHQL_ENDPOINT = "https://api.github.com/graphql"

# Type alias for JSON-compatible values (parsed from json.loads)
type JsonValue = (
    str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
)


def _parse_graphql_response(response: httpx.Response) -> dict[str, JsonValue]:
    """Parse and validate a GraphQL response, returning the data payload."""
    try:
        payload = response.json()
    except json.JSONDecodeError as exc:
        fail(f"GitHub API response was not valid JSON: {exc}")

    if not isinstance(payload, dict):
        fail("GitHub API response was not a JSON object.")

    errors = payload.get("errors")
    if errors:
        fail(f"GitHub API GraphQL errors: {errors}")

    data = payload.get("data")
    if data is None:
        fail("GitHub API returned no data.")
    if not isinstance(data, dict):
        fail("GitHub API returned invalid data payload.")
    return data


def _execute_graphql_attempt(
    token: str, query: str, variables: dict[str, JsonValue]
) -> httpx.Response | None:
    """Execute a single GraphQL request attempt, returning None on connection error."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    try:
        with httpx.Client(timeout=30) as client:
            return client.post(
                GRAPHQL_ENDPOINT,
                json={"query": query, "variables": variables},
                headers=headers,
            )
    except httpx.TransportError:
        return None


def _is_rate_limited(response: httpx.Response) -> bool:
    """Check if response indicates rate limiting."""
    if response.status_code not in (403, 429):
        return False
    if "retry-after" in response.headers:
        return True
    return response.headers.get("x-ratelimit-remaining") == "0"


def _transient(response: httpx.Response | None) -> bool:
    """Keep the GitHub-specific retry decision independent of scheduling."""
    return response is None or _is_rate_limited(response) or response.status_code >= 500


def request_graphql(
    token: str,
    query: str,
    variables: dict[str, JsonValue],
    *,
    sleep: cabc.Callable[[float], None] | None = None,
) -> dict[str, JsonValue]:
    """Execute a GraphQL query with up to four attempts for transient failures.

    Parameters
    ----------
    token : str
        GitHub API token.
    query : str
        GraphQL document.
    variables : dict
        Bindings for the document.
    sleep : callable, optional
        Wait in seconds between attempts, defaulting to the system sleeper.

    Returns
    -------
    dict
        The data object from the successful response.
    """
    request = Retrying(
        retry=retry_if_result(_transient),
        stop=stop_after_attempt(4),
        wait=wait_exponential(),
        sleep=time.sleep if sleep is None else sleep,
        retry_error_callback=lambda state: state.outcome.result(),
    )
    response = request(_execute_graphql_attempt, token, query, variables)
    if response is None:
        fail("GitHub API request failed after retries: connection error")
    if _is_rate_limited(response):
        fail(
            f"GitHub API rate limited ({response.status_code}) after retries: "
            f"{response.text}"
        )
    if response.status_code >= 500:
        fail(f"GitHub API error {response.status_code} after retries: {response.text}")
    if response.status_code >= 400:
        fail(f"GitHub API error {response.status_code}: {response.text}")
    return _parse_graphql_response(response)
