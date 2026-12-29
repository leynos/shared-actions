"""Contract tests for the resolve_version PowerShell helper."""

from __future__ import annotations

import dataclasses
import os
import shutil
import textwrap
import typing as typ
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from plumbum import local

from cmd_utils import RunResult, run_cmd
from test_support.ansi import strip_ansi

if typ.TYPE_CHECKING:
    from collections import abc as cabc
else:  # pragma: no cover - runtime fallback for annotations
    cabc = typ.cast("object", None)


@dataclasses.dataclass
class ExpectedOutput:
    """Expected values for tag-based version resolution outcomes."""

    version: str
    source: str
    log_fragment: str
    warning_fragment: str | None = None


POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")

if POWERSHELL is None:  # pragma: no cover - exercised only when PowerShell is missing
    pytest.skip(
        "PowerShell is required to test resolve_version.ps1",
        allow_module_level=True,
    )


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "resolve_version.ps1"


def _invoke_get_msi_version(candidate: str) -> str | None:
    """Execute Get-MsiVersion with *candidate* and normalize the result.

    Get-MsiVersion is a pure query: the semver-metadata discard warning is
    emitted only at the script's command boundary, and the full-script tests
    assert it there.
    """
    literal = candidate.replace("'", "''")
    command = textwrap.dedent(
        f"""
        . '{SCRIPT_PATH}';
        $result = Get-MsiVersion('{literal}');
        if ($null -eq $result) {{
            Write-Output '__NULL__'
        }} else {{
            Write-Output $result
        }}
        """
    )
    ps_command = local[POWERSHELL]["-NoLogo", "-NoProfile", "-Command", command]
    result = typ.cast("RunResult", run_cmd(ps_command, method="run"))
    output = result.stdout.strip()
    return None if output == "__NULL__" else output


def _run_script(env: dict[str, str]) -> RunResult:
    """Invoke resolve_version.ps1 with the supplied environment overrides."""
    ps_command = local[POWERSHELL]["-NoLogo", "-NoProfile", "-File", str(SCRIPT_PATH)]
    return typ.cast("RunResult", run_cmd(ps_command, method="run", env=env))


def _combined_stream(result: RunResult) -> str:
    """Return stdout and stderr concatenated without colour control codes."""
    return strip_ansi(f"{result.stdout}\n{result.stderr}")


def _read_outputs(path: Path) -> dict[str, str]:
    """Parse ``GITHUB_OUTPUT`` style key=value lines into a mapping."""
    outputs: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        outputs[key] = value
    return outputs


@pytest.fixture
def script_runner(
    tmp_path: Path,
) -> cabc.Callable[[dict[str, str]], tuple[RunResult, Path]]:
    """Provide a helper that runs the script with custom environment variables."""

    def run_with_env(
        env_vars: dict[str, str],
    ) -> tuple[RunResult, Path]:
        """Run the script with ``env_vars`` and return the result and output path."""
        output_file = tmp_path / "output.txt"
        env = os.environ.copy()
        env["GITHUB_OUTPUT"] = str(output_file)
        env.update(env_vars)
        result = _run_script(env)
        return result, output_file

    return run_with_env


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        ("v1", "1.0.0"),
        ("V2", "2.0.0"),
        ("v1.2", "1.2.0"),
        ("1.2.3", "1.2.3"),
        ("  v01.02  ", "1.2.0"),
        ("3", "3.0.0"),
        ("0.1.0-beta1", "0.1.0"),
        ("v2.0.0-rc.1", "2.0.0"),
        ("1.2.3+build5", "1.2.3"),
        ("1.2.3-beta+exp", "1.2.3"),
    ],
)
def test_get_msi_version_accepts_valid_inputs(candidate: str, expected: str) -> None:
    """Return normalized version strings for accepted inputs."""
    assert _invoke_get_msi_version(candidate) == expected


@pytest.mark.parametrize(
    "candidate",
    [
        "",
        "v1.2.3.4",
        "v1..2",
        "v1.2.-1",
        "256.0.0",
        "0.256.0",
        "v1.2.70000",
        "version",
        "-beta",
        "256.0.0-beta",
        "1.2.3-",
        "1.2.3+",
        "1.2.3-beta..exp",
        "1.2.3-01",
        "1.2.3-alpha.01",
        "1.2.3-1\u0661",
        "1.2.3-\u0661a",
        "1.2.3 -beta1",
        "1.2.3 +build5",
    ],
)
def test_get_msi_version_rejects_invalid_inputs(candidate: str) -> None:
    """Reject version strings that fall outside MSI constraints."""
    assert _invoke_get_msi_version(candidate) is None


def test_script_honours_explicit_input_version(
    script_runner: cabc.Callable[[dict[str, str]], tuple[RunResult, Path]],
) -> None:
    """Prefer the explicit version input when provided."""
    result, output_file = script_runner({"INPUT_VERSION": "2.3.4"})
    assert result.returncode == 0
    assert "Resolved version (input): 2.3.4" in result.stdout
    outputs = _read_outputs(output_file)
    assert outputs["version"] == "2.3.4"
    assert outputs["versionSource"] == "input"


@pytest.mark.parametrize(
    ("candidate", "discarded_metadata", "expected_version"),
    [
        ("0.1.0-beta1", "-beta1", "0.1.0"),
        ("1.2.3+build5", "+build5", "1.2.3"),
    ],
)
def test_script_strips_semver_metadata_from_explicit_version(
    script_runner: cabc.Callable[[dict[str, str]], tuple[RunResult, Path]],
    candidate: str,
    discarded_metadata: str,
    expected_version: str,
) -> None:
    """Resolve metadata-bearing inputs to the release triple with a warning."""
    result, output_file = script_runner({"INPUT_VERSION": candidate})
    assert result.returncode == 0
    combined = _combined_stream(result)
    assert f"Discarding semver metadata '{discarded_metadata}'" in combined
    assert f"Resolved version (input): {expected_version}" in combined
    outputs = _read_outputs(output_file)
    assert outputs["version"] == expected_version
    assert outputs["versionSource"] == "input"


def test_script_errors_on_invalid_explicit_version(
    script_runner: cabc.Callable[[dict[str, str]], tuple[RunResult, Path]],
) -> None:
    """Fail fast when the explicit version input does not parse."""
    result, output_file = script_runner({"INPUT_VERSION": "invalid"})
    assert result.returncode != 0
    assert "Invalid MSI version 'invalid'" in _combined_stream(result)
    assert not output_file.exists()


@pytest.mark.parametrize(
    ("tag_name", "expected"),
    [
        (
            "v1.2.3",
            ExpectedOutput(
                version="1.2.3",
                source="tag",
                log_fragment="Resolved version (tag 'v1.2.3'): 1.2.3",
            ),
        ),
        (
            "v0.1.0-beta1",
            ExpectedOutput(
                version="0.1.0",
                source="tag",
                log_fragment="Resolved version (tag 'v0.1.0-beta1'): 0.1.0",
                warning_fragment="Discarding semver metadata '-beta1'",
            ),
        ),
        (
            "v1.2.3+build5",
            ExpectedOutput(
                version="1.2.3",
                source="tag",
                log_fragment="Resolved version (tag 'v1.2.3+build5'): 1.2.3",
                warning_fragment="Discarding semver metadata '+build5'",
            ),
        ),
        (
            "release",
            ExpectedOutput(
                version="0.0.0",
                source="default",
                log_fragment="Tag 'release' does not match",
            ),
        ),
    ],
    ids=["valid_tag", "prerelease_tag", "build_metadata_tag", "invalid_tag"],
)
def test_script_tag_resolution(
    script_runner: cabc.Callable[[dict[str, str]], tuple[RunResult, Path]],
    tag_name: str,
    expected: ExpectedOutput,
) -> None:
    """Resolve or reject tag-based versions and emit appropriate outputs."""
    result, output_file = script_runner(
        {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": tag_name}
    )
    assert result.returncode == 0
    combined = _combined_stream(result)
    assert expected.log_fragment in combined
    if expected.warning_fragment is not None:
        assert expected.warning_fragment in combined
    outputs = _read_outputs(output_file)
    assert outputs["version"] == expected.version
    assert outputs["versionSource"] == expected.source


def test_script_ignores_non_tag_refs(
    script_runner: cabc.Callable[[dict[str, str]], tuple[RunResult, Path]],
) -> None:
    """Fallback to the default version when running on non-tag refs."""
    result, output_file = script_runner(
        {"GITHUB_REF_TYPE": "branch", "GITHUB_REF_NAME": "main"}
    )
    combined = _combined_stream(result)
    assert result.returncode == 0
    assert (
        "Ignoring ref 'main' of type 'branch' when resolving MSI version." in combined
    )
    assert "Resolved version (default): 0.0.0" in combined
    outputs = _read_outputs(output_file)
    assert outputs["version"] == "0.0.0"
    assert outputs["versionSource"] == "default"


# Each example launches a real PowerShell process. Bound the number of launches
# and keep runner startup latency out of the version contract.
_MSI_SETTINGS = settings(max_examples=10, deadline=None, derandomize=True)
_RELEASE = st.tuples(st.integers(0, 255), st.integers(0, 255), st.integers(0, 65535))
_IDENTIFIER = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-",
    min_size=1,
    max_size=12,
)


@_MSI_SETTINGS
@given(
    release=_RELEASE,
    label=_IDENTIFIER,
    number=st.integers(0, 9999),
    mode=st.sampled_from(("pre", "build", "both")),
)
def test_strips_valid_metadata(
    release: tuple[int, int, int], label: str, number: int, mode: str
) -> None:
    """Numeric pre-release identifiers and zero-padded build IDs are valid."""
    triple = ".".join(map(str, release))
    pre = f"-rc{label}.{number}" if mode != "build" else ""
    build = f"+{label}.0{number}" if mode != "pre" else ""
    assert _invoke_get_msi_version(triple + pre + build) == triple


@pytest.mark.parametrize(("index", "limit"), [(0, 255), (1, 255), (2, 65535)])
@_MSI_SETTINGS
@given(release=_RELEASE, offset=st.sampled_from((-1, 0, 1, 2)))
def test_msi_component_limits(
    index: int, limit: int, release: tuple[int, int, int], offset: int
) -> None:
    """Only triples within each MSI component's inclusive limit resolve."""
    parts = list(release)
    parts[index] = limit + offset
    triple = ".".join(map(str, parts))
    assert _invoke_get_msi_version(triple) == (triple if offset <= 0 else None)


@_MSI_SETTINGS
@given(
    release=_RELEASE,
    label=_IDENTIFIER,
    suffix=st.sampled_from(("-rc..{}", "+.{}", "-01.{}", "+{}.", "-{}_")),
)
def test_rejects_broken_metadata(
    release: tuple[int, int, int], label: str, suffix: str
) -> None:
    """Empty identifiers, leading zeroes and illegal characters invalidate a release."""
    triple = ".".join(map(str, release))
    assert _invoke_get_msi_version(triple + suffix.format(label)) is None
