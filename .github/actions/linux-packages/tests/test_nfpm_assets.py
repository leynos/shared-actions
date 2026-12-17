"""Check NFPM release archive names for supported and fallback hosts."""

from __future__ import annotations

import pytest

from test_support.nfpm_installation import _nfpm_asset_name


@pytest.mark.parametrize(
    ("host_os", "host_arch", "asset"),
    [
        ("Linux", "x86_64", "nfpm_2.44.1_Linux_x86_64.tar.gz"),
        ("Linux", "aarch64", "nfpm_2.44.1_Linux_arm64.tar.gz"),
        ("Linux", "arm64", "nfpm_2.44.1_Linux_arm64.tar.gz"),
        ("Darwin", "arm64", "nfpm_2.44.1_Darwin_arm64.tar.gz"),
        ("Linux", "mips64", "nfpm_2.44.1_Linux_x86_64.tar.gz"),
        ("Plan9", "x86_64", "nfpm_2.44.1_Linux_x86_64.tar.gz"),
    ],
    ids=[
        "linux-x64",
        "linux-aarch64",
        "linux-arm64",
        "darwin-arm64",
        "unsupported-architecture",
        "unsupported-os",
    ],
)
def test_nfpm_asset_name_normalizes_supported_platforms(
    host_os: str, host_arch: str, asset: str
) -> None:
    """Host triples select documented release archives and legacy fallbacks.

    Parameters
    ----------
    host_os : str
        Operating system reported by ``uname -s``.
    host_arch : str
        Architecture reported by ``uname -m``.
    asset : str
        Exact release archive selected for this host pair.
    """
    actual = _nfpm_asset_name("v2.44.1", host_os=host_os, host_arch=host_arch)
    assert actual == asset, "The selected asset must match the host mapping"
