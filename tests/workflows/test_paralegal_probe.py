"""Run the image probe with a closed PATH of shell doubles on Linux."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from plumbum import local

from containers.paralegal import preflight
from test_support.plumbum_helpers import run_plumbum_command

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux image probe")
_IMAGE = Path(preflight.__file__).parent
_REVISION = "4f8e7587eef0a22e20fc669bc5a182d10c7e38fc"
_LOCK = "d141c1b03dc759342e399392f203d84d63a59d7a24267ed4eeb617189193a69b"
_VERSION = """commit-hash: e22c616e4e87914135c1db261a03e0437255335e
host: x86_64-unknown-linux-gnu"""


def _stub(path: Path, body: str) -> None:
    """Install a shell double that rejects unexpected invocations."""
    path.write_text(f"#!/bin/sh\nset -eu\n{body}\n")
    path.chmod(0o700)


@pytest.fixture
def prefix(tmp_path: Path) -> Path:
    """Relocate the probe to a synthetic toolchain without host Rust binaries.

    Parameters
    ----------
    tmp_path : Path
        Disposable directory for this invocation.

    Returns
    -------
    Path
        Substitute for the image installation prefix.
    """
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(tmp_path)):
        pytest.skip("probe requires a shell-safe temporary path")
    root = tmp_path / "opt"
    tools = root / "toolchain/bin"
    tools.mkdir(parents=True)
    binaries = root / "bin"
    binaries.mkdir()
    for name in ("grep", "awk", "cat", "readlink"):
        (tools / name).symlink_to(Path("/usr/bin") / name)
    _stub(tools / "id", 'test "$*" = -u && echo 65532')
    _stub(
        tools / "cargo",
        """test "$*" = -vV
echo 'cargo 0.98.0-nightly (7ecf0285e 2026-04-18)'""",
    )
    _stub(
        tools / "rustc",
        f"""case "$*" in
    '--print sysroot') echo "$PARALEGAL_SYSROOT" ;;
    -vV) echo '{_VERSION}' ;;
    *) exit 1 ;;
esac""",
    )
    _stub(
        tools / "ldd",
        """test "$1" = "$PREFIX/bin/paralegal-flow-impl"
echo "librustc_driver.so => $PARALEGAL_SYSROOT/lib/rust.so"
echo "libLLVM.so => $PARALEGAL_SYSROOT/lib/llvm.so" """,
    )
    _stub(
        binaries / "paralegal-flow-impl",
        f"""test "$*" = -vV
test "$PARALEGAL_USE_REAL_RUSTC_VERSION" = 1
echo '{_VERSION}'""",
    )
    _stub(binaries / "cargo-paralegal-flow", 'test "$*" = --help && echo ok > ran')
    (binaries / "paralegal-flow").symlink_to("cargo-paralegal-flow")
    (root / "revision").write_text(f"{_REVISION}\n")
    (root / "lock.sha256").write_text(f"{_LOCK}  Cargo.lock\n")
    (root / "nightly.sha256").write_bytes((_IMAGE / "nightly.sha256").read_bytes())
    script = (_IMAGE / "probe.sh").read_text().replace("/opt", str(root))
    (root / "probe.sh").write_text(script)
    return root


_RUST = 'echo "librustc_driver.so => $PARALEGAL_SYSROOT/lib/r"'
_LLVM = 'echo "libLLVM.so => $PARALEGAL_SYSROOT/lib/llvm"'


@pytest.mark.parametrize(
    ("target", "replacement", "phase"),
    [
        ("", "", ""),
        ("RUSTC_WRAPPER", "stub", "environment"),
        ("RUSTC_WORKSPACE_WRAPPER", "stub", "environment"),
        ("RUSTFLAGS", "-O", "environment"),
        ("CARGO_ENCODED_RUSTFLAGS", "-O", "environment"),
        ("revision", "other", "revision"),
        ("lock.sha256", "other", "lockfile"),
        ("toolchain/bin/id", "echo 0", "identity"),
        ("toolchain/bin/cargo", "echo stable", "cargo"),
        ("toolchain/bin/rustc", "echo /wrong", "sysroot"),
        ("toolchain/bin/rustc", None, "identity"),
        ("toolchain/bin/rustc", 'echo "$PARALEGAL_SYSROOT"', "rustc"),
        ("bin/paralegal-flow-impl", None, "driver"),
        ("bin/paralegal-flow-impl", "echo mismatch", "driver"),
        ("bin/paralegal-flow-impl", "exit 101", "driver"),
        ("toolchain/bin/ldd", _RUST, "libLLVM"),
        ("toolchain/bin/ldd", _LLVM, "librustc_driver"),
        (
            "toolchain/bin/ldd",
            _RUST + '\necho "libLLVM.so => /usr/lib/llvm.so"',
            "libLLVM",
        ),
        (
            "toolchain/bin/ldd",
            _LLVM + '\necho "librustc_driver.so => not found"',
            "librustc_driver",
        ),
        (
            "toolchain/bin/ldd",
            _LLVM + '\necho "librustc_driver.so => /usr/lib/r"',
            "librustc_driver",
        ),
        ("bin/paralegal-flow", None, "shim"),
        ("bin/cargo-paralegal-flow", "exit 1", "shim"),
    ],
)
def test_probe(prefix: Path, target: str, replacement: str | None, phase: str) -> None:
    """Only matching tools, metadata and libraries may reach a working shim.

    Parameters
    ----------
    prefix : Path
        Synthetic installation with the probe and stub executables.
    target : str
        File or variable to change, empty for the positive control.
    replacement : str or None
        Double, metadata or variable value, or None to remove a file.
    phase : str
        Expected diagnostic stage, empty for the positive control.
    """
    overrides = []
    if phase == "environment":
        overrides.append(f"{target}={replacement}")
    elif target:
        path = prefix / target
        path.unlink()
        if replacement is not None:
            _stub(path, replacement)
    sysroot = prefix / "toolchain"
    tools = sysroot / "bin"
    with local.cwd(prefix):
        command = local["/usr/bin/env"][
            "-i",
            f"PREFIX={prefix}",
            f"PATH={tools}",
            f"PARALEGAL_SYSROOT={sysroot}",
            f"CARGO={tools}/cargo",
            f"RUSTC={tools}/rustc",
            *overrides,
            "/bin/sh",
            "probe.sh",
        ]
        result = run_plumbum_command(command)
    if target:
        assert result.returncode != 0, f"accepted broken {target}"
        expected = f"Paralegal probe failed at {phase} (exit {result.returncode})"
        assert expected in result.stderr, result.stderr
        assert not (prefix / "ran").exists(), f"unexpected shim success for {target}"
    else:
        assert result.returncode == 0, result.stderr
        assert (prefix / "ran").read_text() == "ok\n", "shim did not run"
        assert _VERSION in result.stdout, "missing compiler identity"
