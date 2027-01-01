"""Exercise PEP 723 script preparation and execution against the fake uv."""

from __future__ import annotations

import pytest
from _harness import Harness, fixture_text, response, rule

PINNED = (
    "# /// script\n"
    '# requires-python = ">=3.12"\n'
    "# dependencies = [\n"
    '#   "packaging (== 24.2)",\n'
    "#   \"tomli == 2.0.1; python_version < '3.11'\",\n"
    "# ]\n"
    "# ///\n"
)
RANGED = '# /// script\n# dependencies = ["cyclopts>=2.9"]\n# ///\n'
SOURCED = (
    "# /// script\n"
    '# dependencies = ["tool==1.0"]\n'
    "# [tool.uv.sources]\n"
    '# tool = { git = "https://example.invalid/t.git", branch = "main" }\n'
    "# ///\n"
)
OVERRIDDEN = (
    "# /// script\n"
    '# dependencies = ["tool==1.0"]\n'
    "# [tool.uv]\n"
    '# override-dependencies = ["tool>=0"]\n'
    "# ///\n"
)
NOT_A_LIST = "# /// script\n# dependencies = 1\n# ///\n"
OK = [rule(["sync"], response(0)), rule(["run"], response(0))]


def _write(harness: Harness, text: str, *, locked: bool = False) -> None:
    """Put a script, and perhaps its lock, into the repository."""
    (harness.repo / "job.py").write_text(text, encoding="utf-8")
    if locked:
        (harness.repo / "job.py.lock").write_text("version = 1\n", encoding="utf-8")


def test_a_pinned_script_is_prepared_then_run_once_offline(harness: Harness) -> None:
    """Arguments after the script reach the script, not uv."""
    _write(harness, PINNED)
    result = harness.run(["script", "--", "job.py", "--offline-ish", "x"], OK)
    assert result.status == 0, result.stderr
    assert result.argvs() == [
        ["sync", "--script", "job.py", "--offline"],
        ["run", "--offline", "--script", "--", "job.py", "--offline-ish", "x"],
    ], result.argvs()


def test_a_script_lock_is_enforced(harness: Harness) -> None:
    """A committed lock adds `--locked` and `--frozen`, and allows ranges."""
    _write(harness, RANGED, locked=True)
    result = harness.run(["script", "--python", "3.13", "--", "job.py"], OK)
    assert result.status == 0, result.stderr
    assert result.argvs() == [
        ["sync", "--script", "job.py", "--python", "3.13", "--locked", "--offline"],
        [
            "run",
            "--offline",
            "--frozen",
            "--python",
            "3.13",
            "--script",
            "--",
            "job.py",
        ],
    ], result.argvs()


@pytest.mark.parametrize("miss", ["cache_miss", "missing_python_script"])
def test_a_recoverable_miss_prepares_online_once(harness: Harness, miss: str) -> None:
    """Only the preparation goes online; the run stays offline."""
    _write(harness, PINNED)
    rules = [
        rule(
            ["sync", "--script", "job.py", "--offline"],
            response(1, fixture_text(miss)),
        ),
        rule(["sync"], response(0), without=("--offline",)),
        rule(["run"], response(0)),
    ]
    result = harness.run(["script", "--", "job.py"], rules)
    assert result.status == 0, result.stderr
    assert result.argvs() == [
        ["sync", "--script", "job.py", "--offline"],
        ["sync", "--script", "job.py"],
        ["run", "--offline", "--script", "--", "job.py"],
    ], result.argvs()


def test_a_failing_script_runs_only_once(harness: Harness) -> None:
    """The script's status is returned and nothing is retried."""
    _write(harness, PINNED)
    rules = [
        rule(["sync"], response(0)),
        rule(["run"], response(3, fixture_text("cache_miss"))),
    ]
    result = harness.run(["script", "--", "job.py"], rules)
    assert result.status == 3, result.stderr
    assert len(result.argvs()) == 2, result.argvs()


@pytest.mark.parametrize(
    ("text", "named"),
    [
        (RANGED, "cyclopts"),
        (SOURCED, "[tool.uv]"),
        (OVERRIDDEN, "[tool.uv]"),
        (NOT_A_LIST, "not a list"),
    ],
)
def test_an_unlocked_unpinned_script_is_refused(
    harness: Harness, text: str, named: str
) -> None:
    """The refusal names the dependency, the script and the fix; uv is not run."""
    _write(harness, text)
    result = harness.run(["script", "--", "job.py"], OK)
    assert result.status == 2, result.stderr
    for part in (named, "job.py", "uv lock --script job.py"):
        assert part in result.stderr, result.stderr
    assert result.argvs() == [], result.argvs()


@pytest.mark.parametrize(
    "args",
    [
        ["script", "--", "absent.py"],
        ["script", "--with", "x", "--", "job.py"],
        ["script", "--locked", "--", "job.py"],
        ["script", "job.py"],
    ],
)
def test_other_bad_requests_are_refused(harness: Harness, args: list[str]) -> None:
    """A missing script or an option other than `--python` never reaches uv."""
    _write(harness, PINNED)
    result = harness.run(args, OK)
    assert result.status == 2, result.stderr
    assert result.argvs() == [], result.argvs()


@pytest.mark.parametrize(
    "option", [["--with-requirements", "-"], ["--with-requirements=-"]]
)
def test_tool_refuses_requirements_from_standard_input(
    harness: Harness, option: list[str]
) -> None:
    """The probe would read them, and the command would then get none."""
    result = harness.run(["tool", "--from", "ruff==1", *option, "--", "ruff"], OK)
    assert result.status == 2, result.stderr
    assert result.argvs() == [], result.argvs()


@pytest.mark.parametrize(
    "text",
    ["print('no metadata')\n", RANGED + "\n" + RANGED],
    ids=["no-block", "two-blocks"],
)
def test_an_unlocked_script_needs_exactly_one_block(
    harness: Harness, text: str
) -> None:
    """Neither case has a dependency list that can be checked."""
    _write(harness, text)
    result = harness.run(["script", "--", "job.py"], OK)
    assert result.status == 2, result.stderr
    assert "exactly one PEP 723" in result.stderr, result.stderr
    assert result.argvs() == [], result.argvs()


def test_a_failed_online_preparation_stops_the_script(harness: Harness) -> None:
    """The script never runs against an environment that was not prepared."""
    _write(harness, PINNED)
    rules = [
        rule(
            ["sync", "--script", "job.py", "--offline"],
            response(1, fixture_text("cache_miss")),
        ),
        rule(["sync"], response(4), without=("--offline",)),
        rule(["run"], response(0)),
    ]
    result = harness.run(["script", "--", "job.py"], rules)
    assert result.status == 4, result.stderr
    assert [argv[0] for argv in result.argvs()] == ["sync", "sync"], result.argvs()


def test_a_forbidden_online_step_leaves_the_script_unrun(harness: Harness) -> None:
    """With the online step off, a cache miss is final."""
    _write(harness, PINNED)
    rules = [rule(["sync"], response(1, fixture_text("cache_miss")))]
    result = harness.run(
        ["script", "--", "job.py"], rules, env={"UV_GATE_ALLOW_ONLINE": "0"}
    )
    assert result.status == 1, result.stderr
    assert result.argvs() == [["sync", "--script", "job.py", "--offline"]]


@pytest.mark.parametrize("option", [["-p", "3.13"], ["--python=3.13"]])
def test_either_interpreter_spelling_reaches_both_commands(
    harness: Harness, option: list[str]
) -> None:
    """The preparation and the run must use one interpreter."""
    _write(harness, PINNED)
    result = harness.run(["script", *option, "--", "job.py"], OK)
    assert result.status == 0, result.stderr
    assert result.argvs() == [
        ["sync", "--script", "job.py", *option, "--offline"],
        ["run", "--offline", *option, "--script", "--", "job.py"],
    ], result.argvs()


def test_python_without_a_value_is_refused(harness: Harness) -> None:
    """The option cannot swallow the separator."""
    _write(harness, PINNED)
    result = harness.run(["script", "--python", "--", "job.py"], OK)
    assert result.status == 2, result.stderr
    assert result.argvs() == [], result.argvs()
