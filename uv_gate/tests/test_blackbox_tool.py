"""Exercise pinned tool resolution and execution as distinct processes."""

from __future__ import annotations

import pytest
from _harness import ALL_FAILURES, Harness, fixture_text, response, rule

# tool ------------------------------------------------------------------------


def test_tool_runs_a_pinned_tool_offline(harness: Harness) -> None:
    """A pinned tool runs once with `--offline`."""
    result = harness.run(
        ["tool", "--from", "ruff==0.16.4", "--", "ruff", "--version"],
        [rule(["tool", "run"], response(0))],
    )
    assert result.argvs() == [
        [
            "tool",
            "run",
            "--offline",
            "--from",
            "ruff==0.16.4",
            "--",
            "python",
            "-I",
            "-c",
            "pass",
        ],
        [
            "tool",
            "run",
            "--offline",
            "--from",
            "ruff==0.16.4",
            "--",
            "ruff",
            "--version",
        ],
    ], result.argvs()


def test_tool_accepts_the_at_version_form(harness: Harness) -> None:
    """`typos@1.2.3` is a pin without `--from`."""
    result = harness.run(
        ["tool", "--", "typos@1.2.3", "--version"], [rule(["tool", "run"], response(0))]
    )
    assert result.status == 0, result.stderr
    probe = ["--from", "typos==1.2.3", "--", "python", "-I", "-c", "pass"]
    assert result.argvs() == [
        ["tool", "run", "--offline", *probe],
        ["tool", "run", "--offline", "--", "typos@1.2.3", "--version"],
    ], "the probe takes a requirement, the command keeps the form it was given"


@pytest.mark.parametrize(
    "args",
    [
        ["tool", "--from", "ruff", "--", "ruff"],
        ["tool", "--from", "cibuildwheel>=2.16", "--", "cibuildwheel"],
        ["tool", "--", "typos@latest"],
        ["tool", "--", "ruff"],
    ],
)
def test_tool_refuses_unpinned_specs_without_calling_uv(
    harness: Harness, args: list[str]
) -> None:
    """Unpinned tools are refused before uv is run."""
    result = harness.run(args, [rule(["tool", "run"], response(0))])
    assert result.status == 2, result.stderr
    assert "not pinned" in result.stderr, result.stderr
    assert result.argvs() == [], result.argvs()


def test_tool_warms_online_once_on_a_cache_miss(harness: Harness) -> None:
    """A proven miss warms the tool online, once, then it runs."""
    rules = [
        rule(
            ["tool", "run", "--offline"],
            response(1, fixture_text("cache_miss")),
            response(0),
        ),
        rule(["tool", "run"], response(0), without=("--offline",)),
    ]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 0, result.stderr
    assert result.argvs() == [
        [
            "tool",
            "run",
            "--offline",
            "--from",
            "ruff==1",
            "--",
            "python",
            "-I",
            "-c",
            "pass",
        ],
        ["tool", "run", "--from", "ruff==1", "--", "python", "-I", "-c", "pass"],
        ["tool", "run", "--offline", "--from", "ruff==1", "--", "ruff"],
    ], result.argvs()


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_is_a_subprocess_contract(harness: Harness, flag: str) -> None:
    """Run for real, the switch prints one exact line, no stderr, and calls no uv."""
    result = harness.run([flag], [])
    assert result.status == 0, result.stderr
    assert result.stdout == "uv_gate 0.2.6\n", result.stdout
    assert result.stderr == "", result.stderr
    assert result.uv_calls() == [], "uv was called"


def test_tool_online_warm_is_bounded(harness: Harness) -> None:
    """If the warming run also reports a miss, there is no third attempt."""
    rules = [
        rule(["tool", "run"], response(1, fixture_text("cache_miss"))),
    ]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 1, result.stderr
    assert len(result.argvs()) == 2, result.argvs()


@pytest.mark.parametrize(
    ("fixture", "label"),
    [
        pair
        for pair in ALL_FAILURES
        if pair[0]
        not in {
            "cache_miss",
            "stale_offline_ambiguous",
            "offline_registry_download",
            "offline_tool_resolve",
            "missing_python",
            "missing_git_source",
        }
    ],
)
def test_tool_never_retries_other_failures(
    harness: Harness, fixture: str, label: str
) -> None:
    """Every class other than a miss stops at the first attempt and is named."""
    rules = [rule(["tool", "run"], response(9, fixture_text(fixture)))]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 9, result.stderr
    assert len(result.argvs()) == 1, result.argvs()
    assert f"uv-gate: {label}:" in result.stderr, result.stderr


def test_tool_does_not_retry_an_unrecognised_failure(harness: Harness) -> None:
    """Output that matches no signature is one attempt with uv's own status."""
    rules = [rule(["tool", "run"], response(4, "something odd"))]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 4, result.stderr
    assert len(result.argvs()) == 1, result.argvs()


def test_tool_warms_online_once_when_a_registry_package_is_uncached(
    harness: Harness,
) -> None:
    """A package that must be downloaded from a registry earns the online retry."""
    rules = [
        rule(
            ["tool", "run", "--offline"],
            response(1, fixture_text("offline_registry_download")),
            response(0),
        ),
        rule(["tool", "run"], response(0), without=("--offline",)),
    ]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 0, result.stderr
    assert len(result.argvs()) == 3, result.argvs()


def test_tool_warms_online_once_on_offline_resolution(harness: Harness) -> None:
    """An ambiguous offline resolution failure is retried once, then named."""
    rules = [
        rule(
            ["tool", "run", "--offline"],
            response(1, fixture_text("stale_offline_ambiguous")),
        ),
        rule(
            ["tool", "run"],
            response(1, fixture_text("stale_lock_online")),
            without=("--offline",),
        ),
    ]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 1, result.stderr
    assert len(result.argvs()) == 2, result.argvs()
    assert "uv-gate: stale-lock:" in result.stderr, result.stderr


def test_tool_online_step_can_be_forbidden(harness: Harness) -> None:
    """UV_GATE_ALLOW_ONLINE=0 also forbids warming a tool."""
    rules = [rule(["tool", "run"], response(1, fixture_text("cache_miss")))]
    result = harness.run(
        ["tool", "--from", "ruff==1", "--", "ruff"],
        rules,
        env={"UV_GATE_ALLOW_ONLINE": "0"},
    )
    assert result.status == 1, result.stderr
    assert len(result.argvs()) == 1, result.argvs()


# command boundary ------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "boundary"),
    [
        (["run", "--", "--no-offline", "python"], ["--", "--no-offline", "python"]),
        (
            ["tool", "--from", "ruff==1", "--", "ruff", "--no-offline"],
            ["--", "ruff", "--no-offline"],
        ),
    ],
)
def test_the_command_stays_behind_a_literal_separator(
    harness: Harness, args: list[str], boundary: list[str]
) -> None:
    """Words of the command can never be read by uv as its own options."""
    result = harness.run(
        args, [rule(["run"], response(0)), rule(["tool"], response(0))]
    )
    assert result.status == 0, result.stderr
    assert result.argvs()[-1][-len(boundary) :] == boundary, result.argvs()[-1][
        -len(boundary) :
    ]
