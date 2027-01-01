"""Contracts for the pre-install check on Whitaker's rolling assets.

The installer falls back to `cargo install` when a rolling asset is missing,
and that fallback succeeds. A run that took it looks like a working run while
having built its lint tooling from unpinned sources, slowly. The check exists
to make that outcome impossible to reach silently, so its own failure has to be
loud, bounded and specific.
"""

from __future__ import annotations

import importlib.util
import json
import typing as typ
import urllib.error
from pathlib import Path

import pytest

if typ.TYPE_CHECKING:  # pragma: no cover - typing only
    import collections.abc as cabc

_MODULE_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "verify_rolling_assets.py"
)
_spec = importlib.util.spec_from_file_location("verify_rolling_assets", _MODULE_PATH)
assert _spec is not None
assert _spec.loader is not None
verify_rolling_assets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify_rolling_assets)

TARGET = "x86_64-unknown-linux-gnu"
TOOLCHAIN = "nightly-2026-05-28"
SHA = "3bf44b2"
ARCHIVE = f"whitaker-lints-{SHA}-{TOOLCHAIN}-{TARGET}.tar.zst"
COMPLETE = (
    f"manifest-{TARGET}.json",
    f"cargo-dylint-{TARGET}-v6.0.1.tgz",
    f"dylint-link-{TARGET}-v6.0.1.tgz",
    ARCHIVE,
)
MANIFEST = {"git_sha": SHA, "toolchain": TOOLCHAIN, "target": TARGET}


def _responses(
    monkeypatch: pytest.MonkeyPatch,
    pages: cabc.Sequence[tuple[str, ...] | Exception],
    requested: list[str] | None = None,
) -> list[int]:
    """Serve one release listing per attempt, and a fixed manifest.

    Returns a single-element list holding the number of listings served, so a
    test can assert the retry stopped rather than ran to its bound. Every URL
    asked for is appended to ``requested`` when the caller supplies it.
    """
    served = [0]

    def fake_read(url: str, token: str | None) -> bytes:
        """Return the manifest for ``.json`` URLs, or the next queued release listing.

        Each other call consumes one page. The last page repeats once the queue is
        exhausted, and a queued exception is raised instead of returned. The token is
        ignored.
        """
        if requested is not None:
            requested.append(url)
        if url.endswith(".json"):
            return json.dumps(MANIFEST).encode()
        index = min(served[0], len(pages) - 1)
        served[0] += 1
        page = pages[index]
        if isinstance(page, Exception):
            raise page
        return json.dumps({"assets": [{"name": name} for name in page]}).encode()

    monkeypatch.setattr(verify_rolling_assets, "_read", fake_read)
    return served


def _attempt(count: int = 3) -> verify_rolling_assets.Attempt:
    """Return a retry schedule that does not sleep."""
    return verify_rolling_assets.Attempt(count, 0.0)


def test_a_complete_release_returns_the_toolchain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The nightly is what a caller records, so it must come back."""
    served = _responses(monkeypatch, [COMPLETE])

    assert verify_rolling_assets.verify(TARGET, _attempt(), None) == TOOLCHAIN
    assert served[0] == 1, "a complete release must not be polled again"


@pytest.mark.parametrize(
    ("omitted", "expected"),
    [
        pytest.param(
            f"cargo-dylint-{TARGET}-v6.0.1.tgz", "cargo-dylint-", id="cargo-dylint"
        ),
        pytest.param(
            f"dylint-link-{TARGET}-v6.0.1.tgz", "dylint-link-", id="dylint-link"
        ),
        pytest.param(ARCHIVE, "whitaker-lints-", id="lint-archive"),
    ],
)
def test_a_missing_asset_fails_closed_and_names_it(
    monkeypatch: pytest.MonkeyPatch, omitted: str, expected: str
) -> None:
    """Failing without naming the asset leaves an operator nowhere to start."""
    incomplete = tuple(name for name in COMPLETE if name != omitted)
    _responses(monkeypatch, [incomplete])

    with pytest.raises(verify_rolling_assets.AssetsUnavailableError) as error:
        verify_rolling_assets.verify(TARGET, _attempt(), None)

    assert expected in str(error.value)
    assert "releases/download/rolling" in str(error.value), (
        "the message must carry the URL, since the next step is to look there"
    )


def test_a_short_absence_is_waited_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """A republish takes seconds, so arriving mid-publish must not fail.

    This is the whole reason the check retries: the window it guards against
    is the same window a caller may legitimately land in.
    """
    incomplete = tuple(name for name in COMPLETE if name != ARCHIVE)
    served = _responses(monkeypatch, [incomplete, incomplete, COMPLETE])

    assert verify_rolling_assets.verify(TARGET, _attempt(), None) == TOOLCHAIN
    assert served[0] == 3


def test_a_transport_failure_is_retried_then_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rate limit or a blip must not be mistaken for a missing asset."""
    failure = urllib.error.URLError("connection reset")
    _responses(monkeypatch, [failure])

    with pytest.raises(verify_rolling_assets.AssetsUnavailableError) as error:
        verify_rolling_assets.verify(TARGET, _attempt(), None)

    assert "could not read the rolling release" in str(error.value)


def test_a_manifest_without_a_toolchain_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A manifest missing its fields cannot confirm anything.

    Deriving the archive name from an absent `git_sha` would produce a name no
    release could hold, so the failure would read as a missing archive rather
    than a malformed manifest.
    """
    monkeypatch.setattr(
        verify_rolling_assets,
        "_read",
        lambda url, token: (
            json.dumps({"target": TARGET}).encode()
            if url.endswith(".json")
            else json.dumps({"assets": [{"name": n} for n in COMPLETE]}).encode()
        ),
    )

    with pytest.raises(verify_rolling_assets.AssetsUnavailableError) as error:
        verify_rolling_assets.verify(TARGET, _attempt(1), None)

    assert "git_sha or toolchain" in str(error.value)


@pytest.mark.parametrize(
    ("installer_version", "manifest"),
    [
        pytest.param("0.4.1", f"manifest-{TOOLCHAIN}-{TARGET}.json", id="named"),
        pytest.param("0.2.12", f"manifest-{TARGET}.json", id="older"),
    ],
)
def test_the_command_line_reports_the_toolchain(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    installer_version: str,
    manifest: str,
) -> None:
    """The caller reads the nightly from stdout, so it must be alone there.

    The manifest fetched on the way must be the one this installer reads.
    """
    requested: list[str] = []
    _responses(monkeypatch, [COMPLETE], requested)

    exit_code = verify_rolling_assets.main(
        [
            "--target",
            TARGET,
            "--attempts",
            "1",
            "--interval",
            "0",
            "--installer-version",
            installer_version,
            "--toolchain",
            TOOLCHAIN,
        ]
    )

    assert exit_code == 0
    assert capsys.readouterr().out.strip() == TOOLCHAIN
    assert [url.rsplit("/", 1)[1] for url in requested if url.endswith(".json")] == [
        manifest
    ]


def test_the_command_line_fails_closed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing asset must exit non-zero with an annotation."""
    _responses(monkeypatch, [tuple(n for n in COMPLETE if n != ARCHIVE)])

    exit_code = verify_rolling_assets.main(
        ["--target", TARGET, "--attempts", "1", "--interval", "0"]
    )

    assert exit_code == 1
    assert "::error title=Whitaker rolling assets::" in capsys.readouterr().err


def test_retry_diagnostics_stay_off_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The caller captures stdout as the toolchain, so only it may go there.

    The retry path is the republish case this loop exists for, so a diagnostic
    on stdout would contaminate the recorded toolchain every time the retry did
    its job, which is the one case it was added for.
    """
    incomplete = tuple(name for name in COMPLETE if name != ARCHIVE)
    _responses(monkeypatch, [incomplete, COMPLETE])

    exit_code = verify_rolling_assets.main(
        ["--target", TARGET, "--attempts", "2", "--interval", "0"]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out.strip() == TOOLCHAIN
    assert "retrying" in captured.err


@pytest.mark.parametrize(
    ("installer_version", "toolchain", "expected"),
    [
        pytest.param("0.2.12", TOOLCHAIN, f"manifest-{TARGET}.json", id="older"),
        pytest.param(
            "0.4.0", TOOLCHAIN, f"manifest-{TOOLCHAIN}-{TARGET}.json", id="first"
        ),
        pytest.param(
            "1", TOOLCHAIN, f"manifest-{TOOLCHAIN}-{TARGET}.json", id="one-part"
        ),
        pytest.param("0.4.1", "", f"manifest-{TARGET}.json", id="no-toolchain"),
    ],
)
def test_the_manifest_read_is_the_one_the_installer_reads(
    installer_version: str, toolchain: str, expected: str
) -> None:
    """Checking another generation's manifest would pass on the wrong assets."""
    name = verify_rolling_assets.manifest_name(TARGET, installer_version, toolchain)

    assert name == expected
