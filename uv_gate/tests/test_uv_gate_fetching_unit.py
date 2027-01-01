"""Unit tests for ``uv_gate``'s Git trust query, fetching steps and stderr pipe."""

from __future__ import annotations

import os
import pathlib
import subprocess  # exceptions only; nothing is run
import sys
import threading
import time
import typing as typ

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

import uv_gate

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

SEP = os.pathsep


def _raising(error: Exception) -> typ.NoReturn:
    """Raise ``error`` from inside a lambda."""
    raise error


@pytest.mark.parametrize(
    ("answer", "values"),
    [((0, "/a\0/b c\0"), ["/a", "/b c"]), ((1, ""), [])],
)
def test_the_safe_directory_query_returns_the_values(
    capsys: pytest.CaptureFixture[str],
    answer: tuple[int, str],
    values: list[str],
) -> None:
    """Set values come back in order, an unset key as none; nothing is printed."""
    assert uv_gate.safe_directories({}, lambda _: answer) == values, answer
    assert capsys.readouterr() == ("", ""), "the query printed something"


@pytest.mark.parametrize(
    ("run_git", "said"),
    [
        (lambda _: (128, ""), "exited with status 128"),
        (lambda _: _raising(OSError("denied")), "failed: denied"),
        (lambda _: _raising(subprocess.TimeoutExpired("git", 60)), "timed out"),
    ],
)
def test_a_failed_safe_directory_query_raises(
    capsys: pytest.CaptureFixture[str],
    run_git: cabc.Callable[[cabc.Mapping[str, str]], tuple[int, str]],
    said: str,
) -> None:
    """A failed query is told apart from an unset key, and prints nothing."""
    with pytest.raises(uv_gate.GateError, match=said):
        uv_gate.safe_directories({}, run_git)
    assert capsys.readouterr() == ("", ""), "the query printed something"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake git")
def test_a_git_that_hangs_is_stopped(tmp_path: Path) -> None:
    """The default runner kills a silent Git instead of waiting for it."""
    fake = tmp_path / "git"
    fake.write_text("#!/bin/sh\nexec /bin/sleep 30\n", encoding="utf-8")
    fake.chmod(0o755)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        uv_gate._run_git({"PATH": str(tmp_path)}, timeout=0.5)
    assert time.monotonic() - started < 10, "the query was waited for, not stopped"


@given(st.lists(st.text(st.characters(exclude_characters="\0", codec="utf-8"))))
def test_every_trusted_directory_is_carried_over_as_written(
    values: list[str],
) -> None:
    """The count, keys and values describe exactly the list given."""
    env = uv_gate.isolated_git_environment({}, values)
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    assert count == len(values), env
    assert [env[f"GIT_CONFIG_KEY_{n}"] for n in range(count)] == [
        "safe.directory"
    ] * count, env
    assert [env[f"GIT_CONFIG_VALUE_{n}"] for n in range(count)] == values, env
    assert env["GIT_CONFIG_NOSYSTEM"] == "1", env
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull, env


@given(st.lists(st.sampled_from(["", "."]), max_size=4), st.sampled_from(["", "/"]))
def test_no_spelling_of_the_lody_directory_stays_on_path(
    filler: list[str], trailing: str
) -> None:
    """Dot and doubled separators hide nothing, and a sibling is kept."""
    home = "/home/caller"
    spelt = "/".join([home, *filler, ".lody", *filler, "bin"]) + trailing
    sibling = f"{home}/.lody-tools"
    env = uv_gate.clean_environment(
        {"PATH": SEP.join([spelt, sibling])}, pathlib.Path(home)
    )
    assert env["PATH"] == sibling, spelt


@given(st.lists(st.binary(min_size=1, max_size=6000), max_size=6))
@example([b"a" * uv_gate.TAIL_BYTES])
@example([b"a" * uv_gate.TAIL_BYTES, b"b"])
@example([bytes([n]) * 6000 for n in range(40)])
def test_the_stderr_tail_is_the_end_of_the_stream(chunks: list[bytes]) -> None:
    """However the output is split, the tail holds its last bytes and no more."""
    read_end, write_end = os.pipe()
    tail = bytearray()
    exited = threading.Event()
    exited.set()  # nothing is forwarded; only the tail is under test
    stream = os.fdopen(read_end, "rb", buffering=0)
    reader = threading.Thread(target=uv_gate._pump, args=(stream, tail, exited))
    reader.start()
    for chunk in chunks:
        os.write(write_end, chunk)
    os.close(write_end)
    reader.join()
    assert bytes(tail) == b"".join(chunks)[-uv_gate.TAIL_BYTES :], len(tail)


@pytest.mark.parametrize(
    ("args", "spec", "expected"),
    [
        ([], "typos@1.2.3", ["--from", "typos==1.2.3"]),
        ([], "typos==1.2.3", ["--from", "typos==1.2.3"]),
        (["--from", "ruff==1"], "ruff==1", ["--from", "ruff==1"]),
        (["--from=ruff==1"], "ruff==1", ["--from=ruff==1"]),
        ([], "typos@latest", ["--from", "typos@latest"]),
    ],
)
def test_the_probe_is_given_a_requirement(
    args: list[str], spec: str, expected: list[str]
) -> None:
    """Only an exact ``name@version`` command is rewritten for ``--from``."""
    assert uv_gate._probe_options(args, spec) == expected, spec


def _recording_context(
    tmp_path: Path,
    run_git: cabc.Callable[[cabc.Mapping[str, str]], tuple[int, str]],
) -> tuple[uv_gate.Context, Path]:
    """Return a context whose fake uv records the Git settings of each call."""
    seen = tmp_path / "seen"
    fake = tmp_path / "uv"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "${GIT_CONFIG_NOSYSTEM:-0} ${GIT_CONFIG_VALUE_0:-none}" '
        f">> {seen}\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = {"PATH": str(tmp_path)}
    return uv_gate.Context(env, str(fake), tmp_path, run_git), seen


def _prepare(context: uv_gate.Context) -> int:
    """Run ``prepare`` with no options."""
    return uv_gate.prepare(context, [])


def _tool(context: uv_gate.Context) -> int:
    """Run a pinned ``ruff`` through ``tool``."""
    return uv_gate.tool(context, ["--from", "ruff==1"], ["ruff"])


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake uv")
@pytest.mark.parametrize(
    ("command", "fetched"),
    [(_prepare, ["1 /trusted"]), (_tool, ["1 /trusted", "0 none"])],
)
def test_a_fetching_step_carries_what_git_trusts(
    tmp_path: Path,
    command: cabc.Callable[[uv_gate.Context], int],
    fetched: list[str],
) -> None:
    """Each command's fetching step is isolated and keeps the trusted directory."""
    context, seen = _recording_context(tmp_path, lambda _: (0, "/trusted\0"))
    assert command(context) == 0, "the command failed"
    assert seen.read_text(encoding="utf-8").splitlines() == fetched, "wrong settings"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake uv")
@pytest.mark.parametrize(
    "case",
    [(_prepare, ["1 none"]), (_tool, ["1 none", "0 none"])],
)
def test_a_fetching_step_goes_on_when_git_fails(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    case: tuple[cabc.Callable[[uv_gate.Context], int], list[str]],
) -> None:
    """The failure is named once, nothing is carried over and the command runs."""
    command, fetched = case
    context, seen = _recording_context(tmp_path, lambda _: (128, ""))
    assert command(context) == 0, "the command did not go on"
    assert seen.read_text(encoding="utf-8").splitlines() == fetched, "wrong settings"
    said = capfd.readouterr().err
    assert said.count("cannot read safe.directory") == 1, said


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake git")
def test_prepare_goes_on_when_git_stalls(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """A silent Git is stopped and named, and the sync still runs, isolated."""
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\nexec /bin/sleep 30\n", encoding="utf-8")
    git.chmod(0o755)
    context, seen = _recording_context(
        tmp_path, lambda env: uv_gate._run_git(env, timeout=0.5)
    )
    started = time.monotonic()
    assert uv_gate.prepare(context, []) == 0, "the sync did not run"
    assert time.monotonic() - started < 10, "the query was waited for, not stopped"
    assert seen.read_text(encoding="utf-8") == "1 none\n", "expected isolation only"
    assert "cannot read safe.directory" in capfd.readouterr().err, "not reported"


def test_a_host_without_git_has_no_trusted_directory(tmp_path: Path) -> None:
    """No Git on ``PATH`` reads as an unset key, not as a failure."""
    assert uv_gate._run_git({"PATH": str(tmp_path)}) == (1, ""), "expected unset"


@pytest.mark.parametrize("spec", ["python@3.13", "pypy@3.11"])
def test_an_interpreter_selector_reaches_the_probe_as_written(spec: str) -> None:
    """``==`` would ask uv for something else than the command does."""
    assert uv_gate._probe_options([], spec) == ["--from", spec], spec


def test_the_reader_owns_its_pipe_until_end_of_file(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """An abandoned reader keeps its descriptor, and forwards nothing more."""
    read_end, write_end = os.pipe()
    stream = os.fdopen(read_end, "rb", buffering=0)
    tail = bytearray()
    exited = threading.Event()
    exited.set()
    reader = threading.Thread(
        target=uv_gate._pump, args=(stream, tail, exited), daemon=True
    )
    reader.start()
    try:
        os.write(write_end, b"late")
        reader.join(0.2)
        assert not stream.closed, "the descriptor was given up while the pipe was open"
    finally:
        os.close(write_end)
    reader.join(5)
    assert stream.closed, "the reader did not close its own pipe"
    assert capfd.readouterr().err == "", "late output was forwarded"
