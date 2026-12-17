"""Check retry boundaries for owned packaging source cleanup."""

from __future__ import annotations

import pytest

from test_support.packaging_lifecycle import _cleanup_owned_source


class _SharingViolationError(PermissionError):
    """Represent Windows sharing violation 32 on any test host."""

    @property
    def winerror(self) -> int:
        """Return the Windows error code used by the cleanup boundary."""
        return 32


def test_owned_cleanup_retries_windows_sharing_violation() -> None:
    """Retry only until a transient Windows directory lock clears."""
    attempts = 0
    pauses: list[float] = []

    def cleanup() -> None:
        """Simulate a lock released before the third cleanup attempt."""
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            message = "source directory is still in use"
            raise _SharingViolationError(message)

    _cleanup_owned_source(
        cleanup,
        platform="win32",
        pause=pauses.append,
    )

    assert attempts == 3, "Cleanup must stop after the sharing violation clears"
    assert pauses == [0.05, 0.05], "Only failed retry attempts are delayed"


def test_owned_cleanup_reraises_after_bounded_windows_retries() -> None:
    """Preserve the final sharing violation when all cleanup attempts fail."""
    error = _SharingViolationError("source directory remains in use")
    attempts = 0
    pauses: list[float] = []

    def cleanup() -> None:
        """Count attempts while the original sharing violation persists."""
        nonlocal attempts
        attempts += 1
        raise error

    with pytest.raises(_SharingViolationError) as raised:
        _cleanup_owned_source(
            cleanup,
            platform="win32",
            pause=pauses.append,
        )

    assert raised.value is error, "Exhaustion must preserve the filesystem error"
    assert attempts == 5, "Windows cleanup retries must remain bounded"
    assert pauses == [0.05] * 4, "The final failed attempt must not pause again"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_owned_cleanup_does_not_retry_sharing_code_off_windows(
    platform: str,
) -> None:
    """A Windows-shaped sharing error is not retried on other platforms.

    Parameters
    ----------
    platform : str
        Linux or macOS platform simulation verifying that Windows-shaped
        errors do not trigger retries elsewhere.
    """
    error = _SharingViolationError("sharing error outside Windows")
    attempts = 0

    def cleanup() -> None:
        """Expose a Windows-shaped error on a different platform."""
        nonlocal attempts
        attempts += 1
        raise error

    with pytest.raises(_SharingViolationError) as raised:
        _cleanup_owned_source(
            cleanup,
            platform=platform,
            pause=lambda _delay: pytest.fail("Non-Windows cleanup must not retry"),
        )

    assert raised.value is error, "Other platforms must preserve the original error"
    assert attempts == 1, "Non-Windows cleanup must fail immediately"


def test_owned_cleanup_does_not_retry_other_windows_errors() -> None:
    """Access-denied errors are raised immediately instead of retried."""
    error = PermissionError("access denied")
    attempts = 0

    def cleanup() -> None:
        """Record attempts to clean up a directory with access denied."""
        nonlocal attempts
        attempts += 1
        raise error

    with pytest.raises(PermissionError) as raised:
        _cleanup_owned_source(
            cleanup,
            platform="win32",
            pause=lambda _delay: pytest.fail("Access-denied must not be retried"),
        )

    assert raised.value is error, "Unrelated Windows errors must be preserved"
    assert attempts == 1, "Unrelated Windows errors must fail immediately"
