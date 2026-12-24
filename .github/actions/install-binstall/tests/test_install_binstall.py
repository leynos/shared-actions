"""Verify the shared cargo-binstall installer script and its action wrapper."""

from __future__ import annotations

import dataclasses as dc
import os
import shutil
import subprocess
import sys
import typing as typ
import zipfile
from pathlib import Path

import pytest
import yaml

ACTION_PATH = Path(__file__).resolve().parents[1] / "action.yml"
SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "install_binstall.sh"
SHIM_PATH = SCRIPT_PATH.with_name("unzip_shim.sh")
PINNED_VERSION = "1.24.0"
PINNED_SHA256 = "d3a93702160e0ec03e2a4e996855db1f01adee801fb84a43add24e0877ef8eae"

_SHEBANG = "#!/usr/bin/env bash\nset -euo pipefail\n"


def _write(path: Path, body: str) -> None:
    """Write an executable command stub."""
    path.write_text(_SHEBANG + body, encoding="utf-8")
    path.chmod(0o755)


def _install_stubs(stubs: Path, *, sha256: str, reported_version: str) -> None:
    """Create stub `curl` and `sha256sum` commands for an installer run."""
    stubs.mkdir(parents=True, exist_ok=True)
    _write(
        stubs / "curl",
        f"""printf 'curl %s\\n' "$*" >> "$CALLS"
out=""; prev=""
for arg in "$@"; do
  if [ "$prev" = "-o" ]; then out="$arg"; fi
  prev="$arg"
done
cat > "$out" <<'INSTALLER'
#!/usr/bin/env bash
set -euo pipefail
printf 'installer\\n' >> "$CALLS"
if [ "$(grep -c '^installer$' "$CALLS")" -le "${{INSTALLER_FAILURES:-0}}" ]; then
  exit 2
fi
if [ -n "${{ZIP_TO_EXTRACT:-}}" ]; then unzip "$ZIP_TO_EXTRACT"; fi
mkdir -p "$FAKE_BIN_DIR"
printf '#!/usr/bin/env bash\\necho {reported_version}\\n' \\
  > "$FAKE_BIN_DIR/cargo-binstall"
chmod +x "$FAKE_BIN_DIR/cargo-binstall"
INSTALLER
""",
    )
    _write(stubs / "sleep", 'printf "sleep %s\\n" "$1" >> "$CALLS"\n')
    _write(stubs / "sha256sum", f"printf '{sha256}  %s\\n' \"$1\"\n")


def _usable_binstall(stubs: Path, version: str) -> None:
    """Make `cargo binstall -V` succeed with *version*."""
    stubs.mkdir(parents=True, exist_ok=True)
    _write(
        stubs / "cargo",
        # Cargo runs CARGO_HOME/bin first when it is off PATH, else PATH order;
        # repeated and trailing slashes name the same directory.
        'if [ "$1" = binstall ]; then shift\n'
        '  home="$(printf %s "$CARGO_HOME/bin" | tr -s /)"\n'
        '  squeezed="$(printf %s ":$PATH:" | tr -s /)"\n'
        '  case "$squeezed" in\n'
        '    *":$home:"* | *":$home/:"*) exec cargo-binstall "$@" ;;\n'
        "  esac\n"
        '  if [ -x "$CARGO_HOME/bin/cargo-binstall" ]; then\n'
        '    exec "$CARGO_HOME/bin/cargo-binstall" "$@"\n'
        "  fi\n"
        '  exec cargo-binstall "$@"\n'
        "fi\n",
    )
    _write(stubs / "cargo-binstall", f"echo {version}\n")


def _broken_binstall(stubs: Path) -> None:
    """Make `cargo binstall -V` fail, as an unusable shim does."""
    stubs.mkdir(parents=True, exist_ok=True)
    _write(stubs / "cargo", "exit 127\n")


@dc.dataclass(frozen=True)
class _Opts:
    """Describe one installer run: the probe flag and the stubbed world."""

    probe: str | None
    present: str | None = None
    sha256: str = PINNED_SHA256
    reported_version: str = PINNED_VERSION
    cargo_home_binstall: bool = False
    cargo_home_on_path: bool = False
    path_entry_suffix: str = ""
    path_entry_doubled: bool = False
    cargo_home_suffix: str = ""
    zip_to_extract: str | None = None
    without_unzip: bool = False
    installer_failures: int = 0


def _path_entry(cargo_home: Path, opts: _Opts) -> str:
    """Spell `CARGO_HOME/bin` as a PATH entry, with the slash variants asked for."""
    entry = (cargo_home / "bin").as_posix() + opts.path_entry_suffix
    return entry.replace("/", "//") if opts.path_entry_doubled else entry


#: What the script needs from the host, so a PATH without `unzip` still runs it.
_TOOLS = (
    "bash",
    "env",
    "mktemp",
    "mkdir",
    "rm",
    "cp",
    "chmod",
    "dirname",
    "tr",
    "awk",
    "cat",
    "grep",
)


def _toolbox(tmp_path: Path) -> Path:
    """Link the tools the script needs, and nothing else, into one directory."""
    toolbox = tmp_path / "toolbox"
    toolbox.mkdir(exist_ok=True)
    for name in (*_TOOLS, "python3"):
        found = shutil.which(name)
        if found is None:
            pytest.skip(f"{name} not found on PATH")
        link = toolbox / name
        if not link.exists():
            link.symlink_to(found)
    return toolbox


def _run(tmp_path: Path, opts: _Opts) -> subprocess.CompletedProcess[str]:
    """Run the script under stubs and return the completed process."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not found on PATH")
    stubs = tmp_path / "stubs"
    _install_stubs(stubs, sha256=opts.sha256, reported_version=opts.reported_version)
    if opts.present is not None:
        _usable_binstall(stubs, opts.present)
    else:
        _broken_binstall(stubs)
    cargo_home = tmp_path / "cargo-home"
    if opts.cargo_home_binstall:
        _usable_binstall(cargo_home / "bin", "9.9.9")
    env = {
        "PATH": os.pathsep.join(
            [
                stubs.as_posix(),
                *([_path_entry(cargo_home, opts)] if opts.cargo_home_on_path else []),
                *([] if opts.without_unzip else ["/usr/bin", "/bin"]),
                *([_toolbox(tmp_path).as_posix()] if opts.without_unzip else []),
            ]
        ),
        "HOME": tmp_path.as_posix(),
        "CARGO_HOME": cargo_home.as_posix() + opts.cargo_home_suffix,
        "FAKE_BIN_DIR": (cargo_home / "bin").as_posix(),
        "CALLS": (tmp_path / "calls").as_posix(),
        "GITHUB_OUTPUT": (tmp_path / "output").as_posix(),
        "GITHUB_PATH": (tmp_path / "path").as_posix(),
        "INSTALLER_FAILURES": str(opts.installer_failures),
    }
    if opts.probe is not None:
        env["BINSTALL_PROBE"] = opts.probe
    if opts.zip_to_extract is not None:
        env["ZIP_TO_EXTRACT"] = opts.zip_to_extract
    return subprocess.run(  # noqa: S603,TID251 - exercise the shared script.
        [bash, SCRIPT_PATH.as_posix()],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _calls(tmp_path: Path) -> list[str]:
    """Return the recorded stub calls."""
    path = tmp_path / "calls"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _outputs(tmp_path: Path) -> dict[str, str]:
    """Return the step outputs the script wrote."""
    lines = (tmp_path / "output").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines)


def test_manifest_runs_the_shared_script_and_probes_unless_forced() -> None:
    """The wrapper runs the one script, probing by default and not when forced."""
    manifest = yaml.safe_load(ACTION_PATH.read_text(encoding="utf-8"))
    (step,) = manifest["runs"]["steps"]

    assert "install_binstall.sh" in step["run"]
    assert (
        step["env"]["BINSTALL_PROBE"]
        == "${{ inputs.force == 'true' && 'false' || 'true' }}"
    )
    assert manifest["inputs"]["force"]["default"] == "false"
    assert set(manifest["outputs"]) == {"installed", "version", "path"}


def test_a_working_binstall_is_left_alone_when_probing(tmp_path: Path) -> None:
    """A usable cargo-binstall of any version skips the download and the install."""
    result = _run(tmp_path, _Opts(probe="true", present="1.2.3"))

    assert result.returncode == 0, result.stderr
    assert not any(call.startswith(("curl", "installer")) for call in _calls(tmp_path))
    outputs = _outputs(tmp_path)
    assert outputs["installed"] == "false"
    assert outputs["version"] == "1.2.3"


def test_the_reported_path_prefers_cargo_home_when_it_is_off_path(
    tmp_path: Path,
) -> None:
    """With CARGO_HOME/bin off PATH, Cargo searches it first, so it is reported."""
    result = _run(
        tmp_path, _Opts(probe="true", present="1.2.3", cargo_home_binstall=True)
    )

    assert result.returncode == 0, result.stderr
    outputs = _outputs(tmp_path)
    assert outputs["path"].endswith("/cargo-home/bin/cargo-binstall")
    assert outputs["version"] == "9.9.9"


@pytest.mark.parametrize(
    "probe", ["true", "false", None], ids=["probe", "no-probe", "unset"]
)
def test_an_absent_or_unusable_binstall_is_installed_at_the_pin(
    tmp_path: Path, probe: str | None
) -> None:
    """Without a usable cargo-binstall the pinned version is installed and verified."""
    result = _run(tmp_path, _Opts(probe=probe))

    assert result.returncode == 0, result.stderr
    calls = _calls(tmp_path)
    assert any(
        f"cargo-binstall/v{PINNED_VERSION}/install-from-binstall-release.sh" in call
        for call in calls
    )
    assert "installer" in calls
    outputs = _outputs(tmp_path)
    assert outputs["installed"] == "true"
    assert outputs["version"] == PINNED_VERSION
    assert f"cargo-binstall {PINNED_VERSION} verified" in result.stdout
    assert (tmp_path / "path").read_text(encoding="utf-8").strip().endswith("/bin")


def test_without_the_probe_a_present_binstall_is_still_reinstalled(
    tmp_path: Path,
) -> None:
    """setup-rust keeps its always-install behaviour: no probe means no skip."""
    result = _run(tmp_path, _Opts(probe=None, present="1.2.3"))

    assert result.returncode == 0, result.stderr
    assert "installer" in _calls(tmp_path)
    assert _outputs(tmp_path)["installed"] == "true"


def test_a_digest_mismatch_refuses_to_run_the_installer(tmp_path: Path) -> None:
    """An installer whose digest differs from the pin is never executed."""
    result = _run(tmp_path, _Opts(probe="true", sha256="0" * 64))

    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr
    assert "installer" not in _calls(tmp_path)


def test_a_wrong_installed_version_fails(tmp_path: Path) -> None:
    """The step fails when the installed binary reports another version."""
    result = _run(tmp_path, _Opts(probe="true", reported_version="9.9.9"))

    assert result.returncode != 0
    assert f"expected {PINNED_VERSION}" in result.stderr


def test_the_installer_url_uses_the_pinned_tag_over_tls(tmp_path: Path) -> None:
    """The download is pinned to the tag and forced to HTTPS and TLS 1.2."""
    result = _run(tmp_path, _Opts(probe="true"))

    assert result.returncode == 0, result.stderr
    (curl_call,) = [call for call in _calls(tmp_path) if call.startswith("curl")]
    assert "--proto =https" in curl_call
    assert "--tlsv1.2" in curl_call
    assert f"/v{PINNED_VERSION}/" in curl_call


@pytest.mark.parametrize(
    "without_unzip",
    [
        pytest.param(False, id="unzip"),
        pytest.param(
            True,
            id="shim",
            marks=pytest.mark.skipif(
                sys.platform == "win32",
                reason="the PATH without unzip is built from symlinks to POSIX tools",
            ),
        ),
    ],
)
def test_a_failed_installer_is_rerun(tmp_path: Path, *, without_unzip: bool) -> None:
    """Two failed attempts are followed by a third that installs the pin."""
    result = _run(
        tmp_path,
        _Opts(probe="true", installer_failures=2, without_unzip=without_unzip),
    )

    assert result.returncode == 0, result.stderr
    attempts = [call for call in _calls(tmp_path) if not call.startswith("curl")]
    assert attempts == [
        "installer",
        "sleep 2",
        "installer",
        "sleep 4",
        "installer",
    ], "the installer must be rerun after a growing pause until it works"
    assert _outputs(tmp_path)["version"] == PINNED_VERSION, (
        "the successful attempt must leave the pinned version installed"
    )
    assert "metric tool-install.attempts=3" in result.stderr, (
        "the log must say how many attempts the install took"
    )


def test_an_installer_that_keeps_failing_fails_the_step(tmp_path: Path) -> None:
    """The reruns are bounded, and a permanent failure is still a failure."""
    result = _run(tmp_path, _Opts(probe="true", installer_failures=9))

    assert result.returncode != 0, "a permanent failure must fail the step"
    assert "failed after 3 attempts" in result.stderr, (
        "the log must say that the attempts ran out"
    )
    assert _calls(tmp_path).count("installer") == 3, "the reruns must be bounded"
    assert not (tmp_path / "output").exists(), (
        "a failed install must not report an installed version"
    )


def test_the_script_names_the_one_pinned_digest() -> None:
    """The pinned version and digest live together in the script."""
    text: typ.Final = SCRIPT_PATH.read_text(encoding="utf-8")

    assert f'BINSTALL_VERSION="v{PINNED_VERSION}"' in text
    assert PINNED_SHA256 in text


@pytest.mark.parametrize(
    "variant",
    [
        {},
        {"path_entry_suffix": "/"},
        {"path_entry_doubled": True},
        {"cargo_home_suffix": "/"},
        {"cargo_home_suffix": "/", "path_entry_suffix": "/"},
    ],
    ids=["plain", "slashed-entry", "doubled-slashes", "slashed-home", "both-slashed"],
)
def test_cargo_home_on_path_in_any_slash_spelling_follows_path_order(
    tmp_path: Path, variant: dict[str, object]
) -> None:
    """The same directory counts as on PATH however its slashes are spelt."""
    if os.name == "nt":
        pytest.skip("PATH entries are converted by the shell on Windows")
    result = _run(
        tmp_path,
        _Opts(
            probe="true",
            present="1.2.3",
            cargo_home_binstall=True,
            cargo_home_on_path=True,
            **variant,  # type: ignore[arg-type]
        ),
    )

    assert result.returncode == 0, result.stderr
    outputs = _outputs(tmp_path)
    assert outputs["path"].endswith("/stubs/cargo-binstall")
    assert outputs["version"] == "1.2.3"


_ARCHIVE = "cargo-binstall-fake.zip"


def _write_archive(directory: Path) -> None:
    """Create a real zip holding one member the installer expects to unpack."""
    with zipfile.ZipFile(directory / _ARCHIVE, "w") as archive:
        archive.writestr("cargo-binstall.exe", "payload")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "the PATH without unzip is built from symlinks to POSIX tools; the "
        "Windows legs of the runner-backed lanes exercise the real shim"
    ),
)
def test_a_host_without_unzip_gets_the_shim_for_the_installer(tmp_path: Path) -> None:
    """The installer's bare `unzip` unpacks the archive on a host with none."""
    _write_archive(tmp_path)
    result = _run(
        tmp_path,
        _Opts(probe="false", zip_to_extract=_ARCHIVE, without_unzip=True),
    )

    assert result.returncode == 0, result.stderr
    unpacked = tmp_path / "cargo-binstall.exe"
    assert unpacked.read_text(encoding="utf-8") == "payload"
    assert os.access(unpacked, os.X_OK), "the installer runs what the shim unpacks"


def test_a_host_with_unzip_keeps_it(tmp_path: Path) -> None:
    """No shim is put on PATH when the host's own `unzip` is present."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    _write(stubs / "unzip", 'printf \'unzip %s\\n\' "$*" >> "$CALLS"\n')
    result = _run(tmp_path, _Opts(probe="false", zip_to_extract=_ARCHIVE))

    assert result.returncode == 0, result.stderr
    assert f"unzip {_ARCHIVE}" in _calls(tmp_path)


def test_the_shim_unpacks_into_the_current_directory(tmp_path: Path) -> None:
    """Driven directly, the shim unpacks one archive where it is run."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not found on PATH")
    _write_archive(tmp_path)
    result = subprocess.run(  # noqa: S603,TID251 - exercise the shim script.
        [bash, SHIM_PATH.as_posix(), _ARCHIVE],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "cargo-binstall.exe").read_text(encoding="utf-8") == "payload"


def test_the_shim_refuses_a_call_with_no_archive(tmp_path: Path) -> None:
    """Without an archive the shim fails rather than unpacking nothing."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not found on PATH")
    result = subprocess.run(  # noqa: S603,TID251 - exercise the shim script.
        [bash, SHIM_PATH.as_posix()],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode != 0
    assert "no archive named" in result.stderr


_POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the stubs are POSIX shell scripts; the routes do not depend on the OS",
)


def _route_environment(
    tmp_path: Path, *, with_bsdtar: bool, with_python: bool
) -> dict[str, str]:
    """Build an environment that offers the shim only the routes asked for.

    `SYSTEMROOT` names a temporary root, and a stub `cygpath` maps it to
    itself, so the shim's Windows lookup runs on any host. `PATH` holds the stub
    directory and, only when asked, a directory with just `python3`.
    """
    system_root = tmp_path / "windows"
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (system_root / "System32").mkdir(parents=True)
    cygpath = stubs / "cygpath"
    cygpath.write_text('#!/bin/sh\nprintf "%s\\n" "$2"\n', encoding="utf-8")
    cygpath.chmod(0o755)
    if with_bsdtar:
        bsdtar = system_root / "System32" / "tar.exe"
        bsdtar.write_text(
            '#!/bin/sh\nprintf "bsdtar %s\\n" "$*" >> "$CALLS"\n', encoding="utf-8"
        )
        bsdtar.chmod(0o755)
    path = [stubs.as_posix()]
    if with_python:
        python = shutil.which("python3")
        if python is None:
            pytest.skip("python3 not found on PATH")
        toolbox = tmp_path / "python-only"
        toolbox.mkdir()
        (toolbox / "python3").symlink_to(python)
        path.append(toolbox.as_posix())
    return {
        "PATH": os.pathsep.join(path),
        "SYSTEMROOT": system_root.as_posix(),
        "CALLS": (tmp_path / "calls").as_posix(),
    }


def _run_shim(
    tmp_path: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run the shim on the fixture archive in `tmp_path` and return the result."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not found on PATH")
    return subprocess.run(  # noqa: S603,TID251 - exercise the shim script.
        [bash, SHIM_PATH.as_posix(), _ARCHIVE],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@_POSIX_ONLY
def test_the_shim_takes_the_bsdtar_route_when_system32_has_tar(tmp_path: Path) -> None:
    """With `System32/tar.exe` present, bsdtar unpacks and Python is never reached."""
    _write_archive(tmp_path)
    environment = _route_environment(tmp_path, with_bsdtar=True, with_python=False)
    result = _run_shim(tmp_path, environment)

    assert result.returncode == 0, result.stderr
    assert _calls(tmp_path) == [f"bsdtar -xf {_ARCHIVE}"]


@_POSIX_ONLY
def test_the_shim_falls_back_to_python_when_system32_has_no_tar(
    tmp_path: Path,
) -> None:
    """Without bsdtar the Python route unpacks the archive and marks it executable."""
    _write_archive(tmp_path)
    environment = _route_environment(tmp_path, with_bsdtar=False, with_python=True)
    result = _run_shim(tmp_path, environment)

    assert result.returncode == 0, result.stderr
    unpacked = tmp_path / "cargo-binstall.exe"
    assert unpacked.read_text(encoding="utf-8") == "payload"
    assert os.access(unpacked, os.X_OK)
    assert _calls(tmp_path) == []


@_POSIX_ONLY
def test_the_shim_refuses_when_neither_route_exists(tmp_path: Path) -> None:
    """With no bsdtar and no Python the shim fails and says why."""
    _write_archive(tmp_path)
    environment = _route_environment(tmp_path, with_bsdtar=False, with_python=False)
    result = _run_shim(tmp_path, environment)

    assert result.returncode != 0
    assert "neither Windows bsdtar nor Python is available" in result.stderr
    assert not (tmp_path / "cargo-binstall.exe").exists()
