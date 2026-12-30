"""Bound the size and retry lifetime of coverage installer downloads."""

from __future__ import annotations

import http.client
import typing as typ
import urllib.error
import urllib.request

from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

if typ.TYPE_CHECKING:
    from pathlib import Path


class ArchiveTooLargeError(Exception):
    """Report the observed transfer size when the archive exceeds its limit."""

    def __init__(self, bytes_read: int, limit: int) -> None:
        """Record the byte count for the installer diagnostic."""
        super().__init__(f"archive exceeded {limit} bytes (read {bytes_read})")
        self.bytes_read = bytes_read


def _is_temporary(error: BaseException) -> bool:
    """Retry interrupted transfers and transient HTTP responses only."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code in {408, 429, 500, 502, 503, 504}
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    return isinstance(
        error, (ConnectionError, TimeoutError, http.client.IncompleteRead)
    )


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, max=4),
    retry=retry_if_exception(_is_temporary),
    reraise=True,
)
def download_bounded(
    request: urllib.request.Request, destination: Path, limit: int
) -> int:
    """Fetch a trusted HTTPS release with at most three attempts.

    Parameters
    ----------
    request
        The installer's request for a pinned, allow-listed URL.
    destination
        Temporary archive, truncated at the start of each transfer.
    limit
        Maximum number of bytes accepted per transfer.

    Returns
    -------
    int
        Bytes written by the successful attempt.

    Raises
    ------
    ArchiveTooLargeError
        If the transfer crosses the size limit.
    OSError
        If the network or local file fails.
    http.client.IncompleteRead
        If a truncated response persists on the final attempt.

    Examples
    --------
    For a 512-byte response, ``download_bounded(request, archive, 1024)``
    saves the archive and returns 512.
    """
    with (
        urllib.request.urlopen(request, timeout=60) as response,  # noqa: S310
        destination.open("wb") as output,
    ):
        total = 0
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                raise ArchiveTooLargeError(total, limit)
            output.write(chunk)
        # HTTPResponse.read(size) can return early EOF without raising.
        remaining = getattr(response, "length", None)
        if isinstance(remaining, int) and remaining > 0:
            raise http.client.IncompleteRead(chunk, remaining)
        return total
