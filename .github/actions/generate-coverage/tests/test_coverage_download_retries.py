"""Verify clean transfer restarts in both standalone coverage installers."""

from __future__ import annotations

import io
import time
import typing as typ
import urllib.error
import urllib.request

import pytest
import typer

if typ.TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType


class _ShortResponse(io.BytesIO):
    """Report a premature EOF for a fixed-size HTTP response."""

    length = 20


class _Interrupted(io.BytesIO):
    """Report a reset after the first chunk was transferred."""

    def read(self, size: int = -1) -> bytes:
        """Read only one chunk before failing."""
        if self.tell():
            raise ConnectionResetError
        return super().read(size)


@pytest.mark.parametrize("tool", ["nextest", "llvm-cov"])
@pytest.mark.parametrize(
    ("fault", "pauses"),
    [("reset", [2]), ("short", [2]), ("throttled", [2, 4]), ("permanent", [])],
)
def test_retry_downloads(
    tool: str,
    fault: str,
    pauses: list[int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    install_nextest_module: ModuleType,
    install_llvm_cov_module: ModuleType,
) -> None:
    """Truncate failed output and bound transient retries without sleeping."""
    observed: list[float] = []

    def respond(request: urllib.request.Request, *, timeout: float) -> io.BytesIO:
        """Serve a reset, transient error or permanent rejection."""
        if fault == "short":
            return io.BytesIO(b"ok") if observed else _ShortResponse(b"premature")
        if fault == "reset":
            return io.BytesIO(b"ok") if observed else _Interrupted(b"partial bytes")
        status = 503 if fault == "throttled" else 404
        raise urllib.error.HTTPError(request.full_url, status, "unavailable", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    monkeypatch.setattr(time, "sleep", observed.append)
    target = tmp_path / "asset"
    if tool == "nextest":
        download = install_nextest_module._download_archive
        release = next(
            iter(install_nextest_module.CARGO_NEXTEST_RELEASE_ASSETS.values())
        )
    else:
        download = install_llvm_cov_module.download_archive
        release = install_llvm_cov_module.ResolvedTool(
            "test", "https://github.com/example/tool.zip", "", "", "zip", "", (), ""
        )
    if fault in {"reset", "short"}:
        download(release, target)
        assert target.read_bytes() == b"ok"
    else:
        with pytest.raises(typer.Exit):
            download(release, target)
        assert not target.exists()
    assert observed == pauses
