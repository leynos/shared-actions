"""Tests for the manifest resolver.

The resolver is pure: it reads the manifest, prints `key=value` lines, and
performs no side effect. That is what lets every failure be a `status` line
rather than an exception, so one step decides what a failed resolution means
and there is a single place to look when a job stops.
"""

from __future__ import annotations

import subprocess
import sys
import typing as typ

import pytest
from _manifest import RESOLVE_SCRIPT_PATH, SUPPORTED_RUNNERS, TOOL_MANIFEST_PATH

if typ.TYPE_CHECKING:  # pragma: no cover - imported for annotations only
    from pathlib import Path

MANIFEST = """
schema = 1

[[tool]]
name = "widget"
version = "1.2.3"
binary = "widget"
version-args = ["--version"]
version-lead = "widget version"

  [[tool.target]]
  triple = "x86_64-unknown-linux-gnu"
  url = "https://github.com/example/widget/releases/download/v1.2.3/widget.tar.gz"
  sha256 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  member = "widget-1.2.3/widget"
  sidecar-verified = "true"

  [[tool.target]]
  triple = "x86_64-pc-windows-msvc"
  url = "https://github.com/example/widget/releases/download/v1.2.3/widget.zip"
  sha256 = "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"
  member = "widget.exe"
  sidecar-verified = "absent"

[[tool]]
name = "quiet"
version = "0.1.0"
binary = "quiet"
version-args = []

  [[tool.target]]
  triple = "x86_64-unknown-linux-gnu"
  url = "https://github.com/example/quiet/releases/download/v0.1.0/quiet.tgz"
  sha256 = "aaaabbbbccccddddeeeeffff00001111aaaabbbbccccddddeeeeffff00001111"
  member = "quiet"
  sidecar-verified = "false"

[[tool]]
name = "brisk"
version = "2.0.0"
binary = "brisk"
version-args = ["--version"]

  [[tool.target]]
  triple = "x86_64-unknown-linux-gnu"
  url = "https://github.com/example/brisk/releases/download/v2.0.0/brisk.tar.xz"
  sha256 = "1111222233334444555566667777888811112222333344445555666677778888"
  member = "brisk-2.0.0/brisk"
  sidecar-verified = "true"

# Two versions of one tool, the older publishing a Windows ARM64 tarball the
# newer does not, so each version must be resolved on its own entries.
[[tool]]
name = "twin"
version = "0.12.0"
binary = "twin"
version-args = ["--version"]

  [[tool.target]]
  triple = "aarch64-pc-windows-msvc"
  url = "https://github.com/example/twin/releases/download/v0.12.0/twin-arm.tar.gz"
  sha256 = "3333444455556666777788889999aaaa3333444455556666777788889999aaaa"
  member = "twin-0.12.0/twin.exe"
  sidecar-verified = "true"

  [[tool.target]]
  triple = "x86_64-pc-windows-msvc"
  url = "https://github.com/example/twin/releases/download/v0.12.0/twin-old.zip"
  sha256 = "4444555566667777888899990000bbbb4444555566667777888899990000bbbb"
  member = "twin-0.12.0/twin.exe"
  sidecar-verified = "true"

[[tool]]
name = "twin"
version = "0.17.0"
binary = "twin"
version-args = ["--version"]

  [[tool.target]]
  triple = "x86_64-pc-windows-msvc"
  url = "https://github.com/example/twin/releases/download/v0.17.0/twin-new.zip"
  sha256 = "5555666677778888999900001111cccc5555666677778888999900001111cccc"
  member = "twin-0.17.0/twin.exe"
  sidecar-verified = "true"
"""


class Runner(typ.NamedTuple):
    """The pair the resolver maps to a target triple."""

    os: str
    arch: str


#: The runner most tests do not care about, named once so it is not rebuilt
#: in a default argument on every call.
LINUX_X64 = Runner("Linux", "X64")


def resolve(
    manifest_path: Path,
    tool: str,
    version: str,
    runner: Runner = LINUX_X64,
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """Run the resolver and return the process and its parsed output."""
    completed = subprocess.run(  # noqa: S603,TID251 - exercise the shipped script.
        [
            sys.executable,
            str(RESOLVE_SCRIPT_PATH),
            "--manifest",
            str(manifest_path),
            "--tool",
            tool,
            "--version",
            version,
            "--runner-os",
            runner.os,
            "--runner-arch",
            runner.arch,
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    fields = {}
    for line in completed.stdout.splitlines():
        key, _, value = line.partition("=")
        fields[key] = value
    return completed, fields


@pytest.fixture
def manifest(tmp_path: Path) -> Path:
    """Write a small manifest covering the cases that matter."""
    path = tmp_path / "tool-manifest.toml"
    path.write_text(MANIFEST, encoding="utf-8")
    return path


class TestResolution:
    """The ordinary path, and what it publishes."""

    def test_resolves_an_entry_for_this_runner(self, manifest: Path) -> None:
        """Everything a later step needs, and nothing it has to derive."""
        completed, fields = resolve(manifest, "widget", "1.2.3")

        assert completed.returncode == 0, completed.stderr
        assert fields["status"] == "ok"
        assert fields["triple"] == "x86_64-unknown-linux-gnu"
        assert fields["member"] == "widget-1.2.3/widget"
        assert fields["extension"] == "tar.gz"
        assert fields["binary"] == "widget"
        assert fields["expected-version"] == "widget version 1.2.3"
        assert fields["version-check"] == "true"

    def test_a_tool_without_a_lead_keeps_the_derived_expectation(
        self, manifest: Path
    ) -> None:
        """The default is byte-identical to what it always was.

        generate-coverage and ratchet-coverage compare this string against
        the probe's report with `==`, not as a substring, so a change to the
        default composition would break them silently on a runner.
        """
        _completed, fields = resolve(manifest, "brisk", "2.0.0")

        assert fields["expected-version"] == "brisk 2.0.0"

    def test_appends_exe_on_windows(self, manifest: Path) -> None:
        """The probe looks for a file by name, and Windows names it .exe."""
        _completed, fields = resolve(
            manifest, "widget", "1.2.3", Runner("Windows", "X64")
        )

        assert fields["binary"] == "widget.exe"
        assert fields["extension"] == "zip"

    def test_resolves_a_tar_xz_archive(self, manifest: Path) -> None:
        """`.tar.xz` is a tarball extension, not a bare `.xz` guess."""
        completed, fields = resolve(manifest, "brisk", "2.0.0")

        assert completed.returncode == 0, completed.stderr
        assert fields["status"] == "ok"
        assert fields["extension"] == "tar.xz"
        assert fields["member"] == "brisk-2.0.0/brisk"

    def test_reports_a_tool_that_cannot_be_asked_its_version(
        self, manifest: Path
    ) -> None:
        """An empty argument list is a fact about the tool, not an omission.

        dylint-link refuses every argument without a rustup toolchain, so
        there is nothing to read back and the action says so rather than
        pretending it checked.
        """
        _completed, fields = resolve(manifest, "quiet", "0.1.0")

        assert fields["version-check"] == "false"
        assert fields["version-args"] == ""

    def test_carries_the_sidecar_state_through(self, manifest: Path) -> None:
        """Whether a pin has upstream corroboration reaches the log."""
        _completed, fields = resolve(manifest, "widget", "1.2.3")

        assert fields["sidecar-verified"] == "true"


class TestSeveralVersionsOfOneTool:
    """Versions resolve independently, by exact match."""

    def test_each_version_resolves_to_its_own_archive(self, manifest: Path) -> None:
        """Neither version borrows the other's url, digest or member."""
        windows = Runner("Windows", "X64")
        _c, old = resolve(manifest, "twin", "0.12.0", windows)
        _c, new = resolve(manifest, "twin", "0.17.0", windows)

        assert old["status"] == new["status"] == "ok", (old, new)
        assert old["url"].endswith("/v0.12.0/twin-old.zip"), old["url"]
        assert new["url"].endswith("/v0.17.0/twin-new.zip"), new["url"]
        assert old["sha256"] != new["sha256"], "the versions shared one digest"
        assert old["expected-version"] == "twin 0.12.0", old
        assert new["expected-version"] == "twin 0.17.0", new

    def test_a_platform_one_version_lacks_is_refused_for_that_version_only(
        self, manifest: Path
    ) -> None:
        """The older version serves ARM64 and the newer one must not inherit it."""
        arm = Runner("Windows", "ARM64")
        _c, old = resolve(manifest, "twin", "0.12.0", arm)
        _c, new = resolve(manifest, "twin", "0.17.0", arm)

        assert old["status"] == "ok", old
        assert old["extension"] == "tar.gz", old
        assert new["error-kind"] == "unsupported-target", new
        assert "0.17.0" in new["error-message"], new

    def test_a_version_between_the_two_is_refused_and_both_are_listed(
        self, manifest: Path
    ) -> None:
        """No nearest-version fallback, and the message names the choices."""
        _c, fields = resolve(manifest, "twin", "0.15.0")

        assert fields["error-kind"] == "unknown-version", fields
        assert "0.12.0, 0.17.0" in fields["error-message"], fields


class TestFailures:
    """Every failure is data, and names what to do about it."""

    def test_an_unknown_tool_lists_what_there_is(self, manifest: Path) -> None:
        """The next question is always "then what is available?"."""
        completed, fields = resolve(manifest, "sprocket", "1.0.0")

        assert completed.returncode == 0, "resolution failures are data, not exits"
        assert fields["status"] == "error"
        assert fields["error-kind"] == "unknown-tool"
        assert "widget" in fields["error-message"]

    def test_an_unknown_version_says_to_add_it(self, manifest: Path) -> None:
        """The wrong fix is to make the version float, so it is named."""
        _completed, fields = resolve(manifest, "widget", "9.9.9")

        assert fields["error-kind"] == "unknown-version"
        assert "1.2.3" in fields["error-message"]
        assert "float" in fields["error-message"]

    def test_an_unsupported_runner_is_refused(self, manifest: Path) -> None:
        """A triple guessed for an unknown runner would be a wrong download."""
        _completed, fields = resolve(
            manifest, "widget", "1.2.3", Runner("Plan9", "X64")
        )

        assert fields["error-kind"] == "unsupported-runner"

    def test_an_unsupported_target_lists_what_is_offered(self, manifest: Path) -> None:
        """The dylint case: the tool exists, this platform does not."""
        _completed, fields = resolve(
            manifest, "widget", "1.2.3", Runner("macOS", "ARM64")
        )

        assert fields["error-kind"] == "unsupported-target"
        assert "x86_64-unknown-linux-gnu" in fields["error-message"]

    def test_an_unreadable_manifest_exits_two(self, tmp_path: Path) -> None:
        """A broken manifest is this repository's defect, not a caller's.

        It is the one condition that is not a resolvable outcome, so it is
        the one that exits non-zero.
        """
        broken = tmp_path / "broken.toml"
        broken.write_text("this is not toml = = =", encoding="utf-8")

        completed, fields = resolve(broken, "widget", "1.2.3")

        assert completed.returncode == 2
        assert fields["error-kind"] == "manifest-unreadable"


class TestAgainstTheRealManifest:
    """The shipped manifest, resolved for every runner it claims to serve."""

    @pytest.mark.parametrize(
        ("version", "runner_os", "runner_arch", "triple"),
        [
            (version, os, arch, triple)
            for version in ("0.12.0", "0.17.0")
            for (os, arch), triple in SUPPORTED_RUNNERS.items()
            # 0.17.0 was never pinned for Windows ARM64; refused below.
            if (version, os, arch) != ("0.17.0", "Windows", "ARM64")
        ],
    )
    def test_sccache_resolves_on_every_supported_runner(
        self, version: str, runner_os: str, runner_arch: str, triple: str
    ) -> None:
        """Every supported runner resolves sccache, at both pins."""
        completed, fields = resolve(
            TOOL_MANIFEST_PATH, "sccache", version, Runner(runner_os, runner_arch)
        )

        assert completed.returncode == 0, completed.stderr
        assert fields["status"] == "ok", fields
        assert fields["triple"] == triple, fields
        assert fields["expected-version"] == f"sccache {version}", fields
        assert f"/v{version}/" in fields["url"], fields

    def test_sccache_0_17_0_is_refused_on_windows_arm64(self) -> None:
        """No archive was pinned, so resolution fails before any download."""
        _completed, fields = resolve(
            TOOL_MANIFEST_PATH, "sccache", "0.17.0", Runner("Windows", "ARM64")
        )

        assert fields["error-kind"] == "unsupported-target", fields

    @pytest.mark.parametrize(
        ("runner_os", "runner_arch", "extension", "member"),
        [
            ("Linux", "X64", "tar.gz", "x86_64-unknown-linux-musl/sccache"),
            ("Linux", "ARM64", "tar.gz", "aarch64-unknown-linux-musl/sccache"),
            ("Windows", "X64", "zip", "x86_64-pc-windows-msvc/sccache.exe"),
            ("Windows", "ARM64", "tar.gz", "aarch64-pc-windows-msvc/sccache.exe"),
        ],
    )
    def test_sccache_0_12_0_archive_shapes(
        self, runner_os: str, runner_arch: str, extension: str, member: str
    ) -> None:
        """Format and member were read from Mozilla's v0.12.0 assets, not inferred.

        Linux is musl on both architectures; Windows ARM64 is a tarball because
        no zip is published for it.
        """
        _completed, fields = resolve(
            TOOL_MANIFEST_PATH, "sccache", "0.12.0", Runner(runner_os, runner_arch)
        )

        assert fields["extension"] == extension, fields
        assert fields["member"] == f"sccache-v0.12.0-{member}", fields

    def test_merman_fails_closed_on_linux_arm64(self) -> None:
        """Merman publishes no Linux ARM64 archive, so the resolver refuses."""
        _completed, fields = resolve(
            TOOL_MANIFEST_PATH, "merman-cli", "0.7.0", Runner("Linux", "ARM64")
        )

        assert fields["error-kind"] == "unsupported-target", fields

    def test_dylint_fails_closed_off_linux(self) -> None:
        """No macOS or Windows archive exists, so it must refuse to guess."""
        _completed, fields = resolve(
            TOOL_MANIFEST_PATH, "cargo-dylint", "6.0.4", Runner("macOS", "ARM64")
        )

        assert fields["error-kind"] == "unsupported-target"


@pytest.mark.parametrize(("system", "arch"), SUPPORTED_RUNNERS)
def test_actionlint_expects_a_bare_version(system: str, arch: str) -> None:
    """Every pinned actionlint archive reports its version on the first line."""
    completed, fields = resolve(
        TOOL_MANIFEST_PATH, "actionlint", "1.7.12", Runner(system, arch)
    )
    assert completed.returncode == 0, completed.stderr
    assert fields["expected-version"] == "1.7.12"
    assert fields["member"] == (
        "actionlint.exe" if system == "Windows" else "actionlint"
    )
