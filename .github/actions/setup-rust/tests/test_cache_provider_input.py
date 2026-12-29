"""Test cache ownership in the setup-rust composite action."""

from __future__ import annotations

import os
import subprocess

import pytest
import yaml
from hypothesis import example, given, settings
from hypothesis import strategies as st
from setup_rust_test_helpers import ACTION_PATH, get_step, requires_bash


def _load_inputs() -> dict[str, object]:
    """Load the action input declarations."""
    manifest = yaml.safe_load(ACTION_PATH.read_text(encoding="utf-8"))
    return manifest["inputs"]


def _cache_provider_validation_script() -> str:
    """Return the cache-provider validation shell fragment."""
    script = get_step("Validate cache provider").get("run")
    assert isinstance(script, str), "cache-provider validator must be a script"
    return script


def _run_validation(cache_provider: str) -> subprocess.CompletedProcess[str]:
    """Run the cache-provider validator with ``cache_provider``."""
    return subprocess.run(  # noqa: S603,TID251 - exercise the action fragment.
        [requires_bash(), "-c", _cache_provider_validation_script()],
        env={**os.environ, "SR_CACHE_PROVIDER": cache_provider},
        capture_output=True,
        text=True,
        timeout=10,
    )


def _cache_ownership_validation_script() -> str:
    """Return the save-cache validation shell fragment."""
    script = get_step("Validate cache ownership").get("run")
    assert isinstance(script, str), "save-cache validator must be a script"
    return script


def _run_save_cache_validation(save_cache: str) -> subprocess.CompletedProcess[str]:
    """Run the save-cache validator with ``save_cache``."""
    return subprocess.run(  # noqa: S603,TID251 - exercise the action fragment.
        [requires_bash(), "-c", _cache_ownership_validation_script()],
        env={**os.environ, "SR_SAVE_CACHE": save_cache},
        capture_output=True,
        text=True,
        timeout=10,
    )


def _cache_report_script() -> str:
    """Return the bounded cache-decision reporting shell fragment."""
    script = get_step("Report archive cache decisions").get("run")
    assert isinstance(script, str), "cache reporter must be a script"
    return script


def _run_cache_report(
    **report_environment: str,
) -> subprocess.CompletedProcess[str]:
    """Run the cache reporter with explicit action observations."""
    environment = {**os.environ, **report_environment}
    environment.pop("GITHUB_STEP_SUMMARY", None)
    return subprocess.run(  # noqa: S603,TID251 - exercise the action fragment.
        [requires_bash(), "-c", _cache_report_script()],
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
    )


@pytest.mark.parametrize("cache_provider", ["github", "external"])
def test_cache_provider_accepts_supported_owners(cache_provider: str) -> None:
    """Accept the built-in and caller-owned cache modes."""
    result = _run_validation(cache_provider)

    assert result.returncode == 0, result.stderr


def test_cache_provider_rejects_unknown_owner() -> None:
    """Reject cache modes that would leave ownership ambiguous."""
    result = _run_validation("namespace")

    assert result.returncode != 0
    assert "cache-provider must be github or external" in result.stderr


@example(cache_provider="github")
@example(cache_provider="external")
@example(cache_provider="")
@example(cache_provider="GitHub")
@example(cache_provider=" external ")
@given(
    cache_provider=st.text(
        alphabet=st.characters(min_codepoint=1, max_codepoint=0x7E),
        min_size=0,
        max_size=30,
    )
)
@settings(max_examples=40, derandomize=True, deadline=None)
def test_cache_provider_accepts_exactly_the_supported_domain(
    cache_provider: str,
) -> None:
    """Accept only the two exact cache-owner names across bounded text."""
    result = _run_validation(cache_provider)
    is_supported = cache_provider in {"github", "external"}

    assert (result.returncode == 0) is is_supported
    if not is_supported:
        assert "cache-provider must be github or external" in result.stderr


def test_cache_provider_defaults_to_github() -> None:
    """Preserve GitHub caching for existing callers."""
    cache_provider = _load_inputs()["cache-provider"]
    assert isinstance(cache_provider, dict)
    assert cache_provider.get("default") == "github"


def test_external_cache_disables_nested_archive_caches() -> None:
    """Make the caller the sole Cargo and uv cache owner in external mode."""
    cargo_cache = get_step("Cache cargo registry")
    setup_uv = get_step("Install uv")

    assert cargo_cache.get("if") == (
        "${{ inputs.cache-provider == 'github' && inputs.save-cache == 'true' }}"
    )
    setup_uv_inputs = setup_uv.get("with")
    assert isinstance(setup_uv_inputs, dict)
    assert setup_uv_inputs.get("enable-cache") == (
        "${{ inputs.cache-provider == 'github' && "
        "runner.environment == 'github-hosted' }}"
    )


def test_cargo_cache_archives_registry_and_git_index_only() -> None:
    """Cache the Cargo registry and Git index; leave ``target`` to sccache."""
    cargo_cache_inputs = get_step("Cache cargo registry").get("with")

    assert isinstance(cargo_cache_inputs, dict)
    paths = [
        line.strip()
        for line in str(cargo_cache_inputs["path"]).splitlines()
        if line.strip()
    ]
    assert paths == ["~/.cargo/registry", "~/.cargo/git"]


def test_cargo_cache_key_is_profile_agnostic() -> None:
    """Drop the dead ``BUILD_PROFILE`` fragment from the cache key."""
    cargo_cache_inputs = get_step("Cache cargo registry").get("with")

    assert isinstance(cargo_cache_inputs, dict)
    assert cargo_cache_inputs["key"] == (
        "${{ runner.os }}-cargo-"
        "${{ hashFiles('rust-toolchain.toml', '**/Cargo.lock') }}"
    )
    restore_keys = [
        line.strip()
        for line in str(cargo_cache_inputs["restore-keys"]).splitlines()
        if line.strip()
    ]
    assert restore_keys == ["${{ runner.os }}-cargo-"]


@pytest.mark.parametrize(
    ("environment", "expected_notice"),
    [
        (
            {
                "SR_CACHE_PROVIDER": "external",
                "SR_RUNNER_ENVIRONMENT": "self-hosted",
                "SR_UV_STEP_OUTCOME": "success",
                "SR_UV_CACHE_HIT": "true",
                "SR_CARGO_STEP_OUTCOME": "skipped",
                "SR_CARGO_CACHE_HIT": "",
            },
            "provider=external cargo=disabled uv=disabled",
        ),
        (
            {
                "SR_CACHE_PROVIDER": "github",
                "SR_RUNNER_ENVIRONMENT": "github-hosted",
                "SR_UV_STEP_OUTCOME": "success",
                "SR_UV_CACHE_HIT": "false",
                "SR_SAVE_CACHE": "true",
                "SR_CARGO_STEP_OUTCOME": "success",
                "SR_CARGO_CACHE_HIT": "true",
            },
            "provider=github cargo=hit uv=miss",
        ),
        (
            # A restore-only job reports the restore step's result. Reading
            # the skipped save step instead would call every such job
            # "disabled" and hide whether its registry was warm.
            {
                "SR_CACHE_PROVIDER": "github",
                "SR_RUNNER_ENVIRONMENT": "github-hosted",
                "SR_UV_STEP_OUTCOME": "success",
                "SR_UV_CACHE_HIT": "true",
                "SR_SAVE_CACHE": "false",
                "SR_CARGO_STEP_OUTCOME": "skipped",
                "SR_CARGO_CACHE_HIT": "",
                "SR_CARGO_RESTORE_OUTCOME": "success",
                "SR_CARGO_RESTORE_CACHE_HIT": "true",
            },
            "provider=github cargo=hit uv=hit",
        ),
        (
            # An absent flag means the action's default, which is to save,
            # so the save step's result is the one reported.
            {
                "SR_CACHE_PROVIDER": "github",
                "SR_RUNNER_ENVIRONMENT": "github-hosted",
                "SR_UV_STEP_OUTCOME": "success",
                "SR_UV_CACHE_HIT": "true",
                "SR_CARGO_STEP_OUTCOME": "success",
                "SR_CARGO_CACHE_HIT": "false",
            },
            "provider=github cargo=miss uv=hit",
        ),
        (
            {
                "SR_CACHE_PROVIDER": "github",
                "SR_RUNNER_ENVIRONMENT": "github-hosted",
                "SR_UV_STEP_OUTCOME": "failure",
                "SR_UV_CACHE_HIT": "",
                "SR_SAVE_CACHE": "true",
                "SR_CARGO_STEP_OUTCOME": "failure",
                "SR_CARGO_CACHE_HIT": "",
            },
            "provider=github cargo=error uv=error",
        ),
    ],
)
def test_cache_report_uses_bounded_outcomes(
    environment: dict[str, str], expected_notice: str
) -> None:
    """Report enabled, disabled, and failed cache decisions without raw data."""
    result = _run_cache_report(**environment)

    assert result.returncode == 0, result.stderr
    assert expected_notice in result.stdout


def test_a_restore_only_call_uses_the_restore_action() -> None:
    """The two cache steps are mutually exclusive and read the same key.

    A job that does not own the key still wants a warm registry, so it
    restores rather than skipping the cache entirely. Reading a different
    key would warm nothing; saving from both steps would put the
    contention back.
    """
    saving = get_step("Cache cargo registry")
    restoring = get_step("Restore the cargo registry cache")

    assert str(saving.get("uses", "")).startswith("actions/cache@")
    assert str(restoring.get("uses", "")).startswith("actions/cache/restore@")
    assert restoring.get("if") == (
        "${{ inputs.cache-provider == 'github' && inputs.save-cache == 'false' }}"
    )

    saving_inputs = saving.get("with")
    restoring_inputs = restoring.get("with")
    assert isinstance(saving_inputs, dict)
    assert isinstance(restoring_inputs, dict)
    assert restoring_inputs["key"] == saving_inputs["key"]
    assert restoring_inputs["path"] == saving_inputs["path"]


def test_save_cache_defaults_to_saving() -> None:
    """An existing caller keeps writing the key it wrote before.

    The input is additive. Any default but "true" would silently make
    every current consumer a reader, and the cache would stop being
    written at all.
    """
    save_cache = _load_inputs()["save-cache"]
    assert isinstance(save_cache, dict)
    assert save_cache.get("default") == "true"


@pytest.mark.parametrize("value", ["yes", "TRUE", "1", ""])
def test_save_cache_rejects_values_that_are_not_true_or_false(value: str) -> None:
    """A near miss fails rather than being read as "not false".

    Reading an unrecognised value as saving would make a second writer of
    a key that must have one owner, which is the defect this input exists
    to prevent.
    """
    result = _run_save_cache_validation(value)

    assert result.returncode != 0
    assert "save-cache must be true or false" in result.stderr


def test_invalid_provider_cannot_enter_the_always_run_notice() -> None:
    """Failed validation must not leak arbitrary caller data."""
    result = _run_cache_report(SR_CACHE_PROVIDER="private/path", SR_RUNNER_OS="private")

    assert result.returncode == 0, result.stderr
    assert "private" not in result.stdout + result.stderr
    assert "os=unknown provider=unknown cargo=error uv=error" in result.stdout


@pytest.mark.parametrize("runner", ["Linux", "Windows", "macOS"])
def test_missing_uv_observation_is_not_a_cargo_cache_miss(runner: str) -> None:
    """Only actions/cache documents an empty hit output as a miss."""
    result = _run_cache_report(
        SR_RUNNER_OS=runner,
        SR_CACHE_PROVIDER="github",
        SR_RUNNER_ENVIRONMENT="github-hosted",
        SR_UV_STEP_OUTCOME="success",
        SR_UV_CACHE_HIT="",
        SR_CARGO_STEP_OUTCOME="success",
        SR_CARGO_CACHE_HIT="",
    )

    assert result.returncode == 0, result.stderr
    assert f"os={runner} provider=github cargo=miss uv=unavailable" in result.stdout
