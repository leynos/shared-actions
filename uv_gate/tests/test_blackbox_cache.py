"""Black-box tests for the cache location and the offline tool resolve."""

from __future__ import annotations

from _harness import (
    OFFLINE_SYNC,
    Harness,
    fixture_text,
    response,
    rule,
)


def test_a_forced_colour_cache_answer_never_creates_a_junk_directory(
    harness: Harness,
) -> None:
    """With FORCE_COLOR set, the cache is the plain path and the repo stays clean."""
    result = harness.run(
        ["prepare"], [rule(OFFLINE_SYNC, response(0))], env={"FORCE_COLOR": "1"}
    )
    assert result.status == 0
    assert result.uv_calls()[0]["env"]["UV_CACHE_DIR"] == str(harness.cache)
    assert harness.cache.is_dir()
    assert [entry.name for entry in harness.repo.iterdir()] == []


def test_a_relative_cache_answer_is_refused_by_name(harness: Harness) -> None:
    """A cache path that is not absolute ends the run with a named refusal."""
    result = harness.run(
        ["prepare"],
        [rule(OFFLINE_SYNC, response(0))],
        env={"FAKE_UV_CACHE": "relative/cache"},
    )
    assert result.status == 2
    assert "not an absolute path" in result.stderr
    assert result.uv_calls() == []
    assert list(harness.repo.iterdir()) == []


def test_ci_cache_location_is_the_one_the_helper_uses(harness: Harness) -> None:
    """On GitHub Actions the cache that setup-uv restores is used, not uv's own."""
    ci_cache = harness.root / "ci-cache"
    result = harness.run(
        ["prepare"],
        [rule(OFFLINE_SYNC, response(0))],
        env={"GITHUB_ACTIONS": "true", "UV_CACHE_DIR": str(ci_cache)},
    )
    assert result.status == 0
    assert result.uv_calls()[0]["env"]["UV_CACHE_DIR"] == str(ci_cache)
    assert ci_cache.is_dir()
    assert not harness.cache.exists()


def test_ci_cache_location_must_be_absolute(harness: Harness) -> None:
    """A relative UV_CACHE_DIR in CI is refused rather than made in the repo."""
    result = harness.run(
        ["prepare"],
        [rule(OFFLINE_SYNC, response(0))],
        env={"GITHUB_ACTIONS": "true", "UV_CACHE_DIR": ".uv-cache"},
    )
    assert result.status == 2
    assert "not an absolute path" in result.stderr
    assert list(harness.repo.iterdir()) == []


def test_tool_warms_online_once_after_an_unsatisfiable_offline_resolve(
    harness: Harness,
) -> None:
    """The plural wording of a tool resolve failure earns the one online attempt."""
    rules = [
        rule(
            ["tool", "run", "--offline"],
            response(1, fixture_text("offline_tool_resolve")),
            response(0),
        ),
        rule(["tool", "run"], response(0), without=("--offline",)),
    ]
    result = harness.run(["tool", "--from", "ruff==1", "--", "ruff"], rules)
    assert result.status == 0
    assert len(result.argvs()) == 3, (
        "expected an offline probe, an online warm-up and the offline execution: "
        f"{result.argvs()}"
    )


def test_ci_cache_location_keeps_a_trailing_space(harness: Harness) -> None:
    """Whitespace is part of the path: the cache CI saves is used exactly."""
    ci_cache = harness.root / "ci cache "
    result = harness.run(
        ["prepare"],
        [rule(OFFLINE_SYNC, response(0))],
        env={"GITHUB_ACTIONS": "true", "UV_CACHE_DIR": str(ci_cache)},
    )
    assert result.status == 0
    assert result.uv_calls()[0]["env"]["UV_CACHE_DIR"] == str(ci_cache)
    assert ci_cache.is_dir()


def test_ci_cache_location_with_a_leading_space_is_relative(harness: Harness) -> None:
    """A value that only looks absolute after trimming is refused, not trimmed."""
    result = harness.run(
        ["prepare"],
        [rule(OFFLINE_SYNC, response(0))],
        env={"GITHUB_ACTIONS": "true", "UV_CACHE_DIR": f" {harness.root}/cache"},
    )
    assert result.status == 2
    assert "not an absolute path" in result.stderr
