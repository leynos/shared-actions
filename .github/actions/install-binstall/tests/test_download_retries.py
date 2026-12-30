"""Check that tool downloads survive a dropped connection and a throttling server.

Each test runs a shipped step with the real ``curl`` against a local server, so
it shows what a caller sees rather than which options are written.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses as dc
import hashlib
import http.server
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import typing as typ
from pathlib import Path

import pytest
import yaml

if typ.TYPE_CHECKING:
    import collections.abc as cabc

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the steps run under Bash with POSIX stand-ins on PATH",
)

_GITHUB = Path(__file__).resolve().parents[3]
_ACTIONS = _GITHUB / "actions"
_NFPM = b"#!/bin/sh\necho nfpm\n"

#: Sends every request to the local server and otherwise leaves curl alone.
_CURL = """#!/usr/bin/env bash
set -euo pipefail
args=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --proto) shift ;;
    https://*) args+=("$TEST_SERVER/${1#https://}") ;;
    *) args+=("$1") ;;
  esac
  shift
done
exec "$REAL_CURL" "${args[@]}"
"""


def _archive() -> bytes:
    """Return a release archive holding only a stand-in ``nfpm``."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo("nfpm")
        member.size, member.mode = len(_NFPM), 0o755
        archive.addfile(member, io.BytesIO(_NFPM))
    return buffer.getvalue()


@dc.dataclass
class _Server:
    """Describe the local server: how it fails first and what it was asked for."""

    fault: str
    url: str = ""
    requests: list[str] = dc.field(default_factory=list)
    archive: bytes = dc.field(default_factory=_archive)

    def body(self, path: str) -> bytes:
        """Return the content for *path*, with checksums that match the archive."""
        if path.startswith("/issuer/"):
            claims = {
                "job_workflow_ref": "example/actions/.github/workflows/test.yml@main",
                "job_workflow_sha": "1" * 40,
            }
            payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
            return json.dumps({"value": f"header.{payload}.signature"}).encode()
        if path.endswith("checksums.txt"):
            digest = hashlib.sha256(self.archive).hexdigest()
            names = {
                Path(seen).name for seen in self.requests if seen.endswith(".tar.gz")
            }
            return "".join(f"{digest}  {name}\n" for name in sorted(names)).encode()
        return self.archive if path.endswith(".tar.gz") else b"content\n"


@contextlib.contextmanager
def _serve(fault: str) -> cabc.Iterator[_Server]:
    """Serve on a local port, failing the first request for each path."""
    server = _Server(fault)

    class Handler(http.server.BaseHTTPRequestHandler):
        """Fail the first request for a path, then answer normally."""

        def do_GET(self) -> None:
            """Answer one request."""
            is_first = self.path not in server.requests
            server.requests.append(self.path)
            if is_first and server.fault in {"reset", "partial"}:
                if server.fault == "partial":
                    body = server.body(self.path)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body[: len(body) // 2])
                    self.wfile.flush()
                self.connection.setsockopt(
                    socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                )
                self.connection.close()
                self.close_connection = True
                return
            if server.fault == "throttle":
                self.send_response(503)
                self.send_header("Retry-After", "3600")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = server.body(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

        def do_HEAD(self) -> None:
            """Answer a request for headers only."""
            self.do_GET()

        def finish(self) -> None:
            """Ignore the broken pipe that a deliberate reset leaves behind."""
            with contextlib.suppress(OSError, ValueError):
                super().finish()

        def log_message(self, *_args: object) -> None:
            """Keep the test output quiet."""

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        server.url = f"http://127.0.0.1:{httpd.server_address[1]}"
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            httpd.shutdown()
            thread.join(timeout=5)


def _step(action: str, name: str) -> str:
    """Return the shell of one named step of an action."""
    manifest = yaml.safe_load((_ACTIONS / action / "action.yml").read_text("utf-8"))
    (script,) = [
        step["run"] for step in manifest["runs"]["steps"] if step.get("name") == name
    ]
    return script.replace(
        "${{ inputs.openbsd-nightly }}", "nightly-2025-07-20"
    ).replace("${{ github.action_path }}", (_ACTIONS / action).as_posix())


#: How to obtain each step's shell command line.
_STEPS = {
    "binstall": lambda: f"bash {_GITHUB / 'scripts' / 'install_binstall.sh'}",
    "oidc": lambda: _step("resolve-workflow-source", "Resolve workflow source"),
    "nfpm": lambda: _step("install-nfpm", "Install nfpm"),
    "nightly": lambda: _step(
        "setup-rust",
        "Install nightly toolchain (needed for OpenBSD cross-compilation)",
    ),
}


def _run(
    tmp_path: Path, name: str, server: _Server
) -> subprocess.CompletedProcess[str]:
    """Run one shipped step with its requests sent to *server*."""
    bash, curl = shutil.which("bash"), shutil.which("curl")
    if bash is None or curl is None:
        pytest.skip("bash and curl are required")
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    stand_ins = {
        "curl": _CURL,
        "rustup": '#!/bin/sh\necho "rustup $*"\n',
        "rustc": "#!/bin/sh\necho /sysroot\n",
    }
    for command, body in stand_ins.items():
        (stubs / command).write_text(body, encoding="utf-8")
        (stubs / command).chmod(0o755)
    return subprocess.run(  # noqa: S603,TID251 - exercise the shipped step.
        [bash, "-e", "-o", "pipefail", "-c", _STEPS[name]()],
        cwd=tmp_path,
        env={
            "PATH": os.pathsep.join([stubs.as_posix(), "/usr/bin", "/bin"]),
            "HOME": tmp_path.as_posix(),
            "REAL_CURL": curl,
            "TEST_SERVER": server.url,
            "RUNNER_TEMP": tmp_path.as_posix(),
            "GITHUB_ACTION_PATH": (_ACTIONS / "resolve-workflow-source").as_posix(),
            "GITHUB_OUTPUT": (tmp_path / "output").as_posix(),
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://issuer/request?test=1",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "fixture",
            "GITHUB_ENV": (tmp_path / "env").as_posix(),
            "GITHUB_PATH": (tmp_path / "path").as_posix(),
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    ("name", "fault"),
    [
        ("binstall", "reset"),
        ("binstall", "partial"),
        ("nfpm", "reset"),
        ("nfpm", "partial"),
        ("oidc", "partial"),
        ("oidc", "reset"),
        # This step asks for headers only, so it has no body to cut short.
        ("nightly", "reset"),
    ],
)
def test_a_broken_connection_is_retried(tmp_path: Path, name: str, fault: str) -> None:
    """Every download is asked for again, whether or not some of it arrived."""
    with _serve(fault) as server:
        result = _run(tmp_path, name, server)

    asked = {path: server.requests.count(path) for path in server.requests}
    assert asked, "the step must have asked for its download"
    assert set(asked.values()) == {2}, f"each download must be tried twice: {asked}"
    if name == "binstall":
        # The digest check that follows still refuses the stand-in content.
        assert "checksum mismatch" in result.stderr, result.stderr
        assert result.returncode != 0, "a retry must not weaken the digest check"
        return
    assert result.returncode == 0, result.stderr
    if name == "oidc":
        assert "repo=example/actions" in (tmp_path / "output").read_text("utf-8")
    if name == "nfpm":
        assert (tmp_path / "nfpm").read_bytes() == _NFPM, "nfpm must be installed"


@pytest.mark.parametrize("name", list(_STEPS))
def test_a_long_retry_after_does_not_stall_the_step(tmp_path: Path, name: str) -> None:
    """A server asking for an hour's wait fails the step instead of stalling it."""
    with _serve("throttle") as server:
        result = _run(tmp_path, name, server)

    assert result.returncode != 0, "a throttled download must fail the step"
    assert len(server.requests) == 3, "the first download must be tried three times"


@pytest.mark.parametrize(("failures", "status"), [(2, 0), (3, 7)])
def test_an_inherited_errexit_does_not_stop_the_retries(
    tmp_path: Path, failures: int, status: int
) -> None:
    """A caller that exports ``errexit`` still gets every attempt."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is required")
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    flaky = f"""#!/bin/sh
echo attempt >> "{tmp_path}/attempts"
[ "$(wc -l < "{tmp_path}/attempts")" -gt {failures} ] || exit 7
"""
    for command, body in {"flaky": flaky, "sleep": "#!/bin/sh\n"}.items():
        (stubs / command).write_text(body, encoding="utf-8")
        (stubs / command).chmod(0o755)

    result = subprocess.run(  # noqa: S603,TID251 - exercise the shipped script.
        [bash, (_GITHUB / "scripts" / "run_with_retries.sh").as_posix(), "flaky"],
        env={
            "PATH": os.pathsep.join([stubs.as_posix(), "/usr/bin", "/bin"]),
            "SHELLOPTS": "errexit",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == status, result.stderr
    attempts = (tmp_path / "attempts").read_text(encoding="utf-8").splitlines()
    assert len(attempts) == 3, "every attempt must be made"


def test_codescene_retries_reset_but_refuses_bad_digest(tmp_path: Path) -> None:
    """Retry a partial transfer once, then refuse bad bytes without retrying."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is required")
    # Use the shipped CLI and its actual opener. Simulate a reset at the
    # network boundary without accepting an untrusted URL in the manifest.
    (tmp_path / "sitecustomize.py").write_text(
        """
import io
import urllib.request
from pathlib import Path


class Body(io.BytesIO):
    def geturl(self):
        return self.url

    def read(self, size):
        if self.tell() and Path("attempts").read_text() == "x":
            raise ConnectionResetError("reset during transfer")
        return super().read(size)


def respond(self, request, **kwargs):
    with open("attempts", "a") as log:
        log.write("x")
    body = Body(b"bad digest")
    body.url = request.full_url
    return body


urllib.request.OpenerDirector.open = respond
""",
        encoding="utf-8",
    )
    result = subprocess.run(  # noqa: S603,TID251 - exercise the shipped step.
        [
            bash,
            "-e",
            "-c",
            _step("upload-codescene-coverage", "Install CodeScene Coverage CLI"),
        ],
        cwd=tmp_path,
        env={
            "PATH": os.pathsep.join(
                [str(Path(sys.executable).parent), "/usr/bin", "/bin"]
            ),
            "PYTHONPATH": str(tmp_path),
            "HOME": str(tmp_path),
            "ACTION_PATH": str(_ACTIONS / "upload-codescene-coverage"),
            "CLI_VERSION": "1.0.101",
            "ARCHIVE_CHECKSUM": "",
            "RUNNER_OS": "Linux",
            "RUNNER_ARCH": "X64",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    assert (tmp_path / "attempts").read_text(encoding="utf-8") == "xx"
    assert "reset during transfer" in result.stderr
    assert "digest does not match" in result.stderr
    assert not (tmp_path / ".local/bin/cs-coverage").exists()
