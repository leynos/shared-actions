"""Check Linux package target projections and direct script imports."""

from __future__ import annotations

from pathlib import Path

import pytest
from plumbum import local

from cmd_utils_importer import import_cmd_utils
from linux_architectures import (
    UnsupportedTargetError,
    deb_arch_for_target,
    nfpm_arch_for_target,
)


@pytest.mark.parametrize(
    ("prefix", "nfpm", "deb"),
    [
        ("x86_64", "amd64", "amd64"),
        ("i686", "386", "i386"),
        ("i586", "386", "i386"),
        ("i386", "386", "i386"),
        ("aarch64", "arm64", "arm64"),
        ("arm64", "arm64", "arm64"),
        ("armv7", "arm", "armhf"),
        ("armv7l", "arm", "armhf"),
        ("armv6", "arm", "armhf"),
        ("armv6l", "arm", "armhf"),
        ("riscv64gc", "riscv64", "riscv64"),
        ("powerpc64le", "ppc64le", "ppc64el"),
        ("ppc64le", "ppc64le", "ppc64el"),
        ("s390x", "s390x", "s390x"),
        ("loongarch64", "loong64", "loong64"),
        ("loong64", "loong64", "loong64"),
    ],
)
@pytest.mark.parametrize("separator", ["-", "_"])
def test_linux_architecture_labels(
    prefix: str, nfpm: str, deb: str, separator: str
) -> None:
    """Distinguish GOARCH and Debian names across target families."""
    target = f"{prefix.upper()}{separator}unknown-linux-gnu"
    assert nfpm_arch_for_target(target) == nfpm
    assert deb_arch_for_target(target) == deb


def test_unsupported_target_preserves_spelling() -> None:
    """Keep the caller's original input available for diagnostics."""
    target = "MiPs64-unknown-linux-gnu"
    for project in (nfpm_arch_for_target, deb_arch_for_target):
        with pytest.raises(UnsupportedTargetError) as error:
            project(target)
        assert error.value.target == target


@pytest.mark.parametrize(
    "script",
    [
        "linux-packages/scripts/package.py",
        "validate-linux-packages/scripts/validate.py",
    ],
)
def test_foreign_working_directory(script: str, tmp_path: Path) -> None:
    """Both downloaded scripts can import the mapping outside the checkout."""
    path = Path(__file__).resolve().parents[2] / script
    with local.cwd(tmp_path), local.env(PYTHONPATH=""):
        import_cmd_utils().run_cmd(local["uv"]["run", str(path), "--help"])
