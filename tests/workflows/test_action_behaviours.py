"""Behavioural tests for composite actions using act.

These tests invoke the composite actions via act to verify end-to-end behaviour.
They require Docker/Podman and act to be available, and must be opted into via
the ACT_WORKFLOW_TESTS=1 environment variable.

Run with:
    ACT_WORKFLOW_TESTS=1 sudo -E make test
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from pathlib import Path

from .conftest import ActConfig, run_act, skip_unless_act, skip_unless_workflow_tests

# Sentinel prefix indicating a path relative to the temp base directory.
_TEMP_PATH_PREFIX = "@temp:"


@dataclasses.dataclass(slots=True)
class WorkflowRun:
    """Specification for a workflow run."""

    workflow: str
    event: str
    job: str


@dataclasses.dataclass(slots=True)
class EnvOverrideTestCase:
    """Test case specification for environment override tests."""

    workflow: str
    job: str
    container_env_template: dict[str, str]
    expected_patterns: list[tuple[str, str]]
    #: Seconds act may run before the harness kills it. The default suits a
    #: fixture that mostly starts containers; a fixture that installs a Rust
    #: toolchain and builds on a cold runner needs the larger budget, and a
    #: measured CI run of `generate-coverage-out-no-suffix` was killed at 300 s
    #: while still working. Same shape as `test_rustflags_export_workflow`.
    timeout: int = 300
    #: Assert that act published no artefact payload. The harness always
    #: passes `--artifact-server-path`, so an upload would land under it as
    #: `<runId>/<name>/<name>.zip`; the run variables the lane sets include
    #: `publish-artefact: ${{ !env.ACT }}`, which suppresses that upload under
    #: act. Checking the directory is what observes the gate: the log patterns
    #: above would still pass if the gate were deleted, because the `out` step
    #: runs either way. Paired with `container_env_template` being empty --
    #: injecting an input would be a second way for the name to change, and a
    #: failure could no longer be attributed to the gate.
    assert_no_artefacts: bool = False

    def __post_init__(self) -> None:
        """Reject a case whose two fields cannot mean what they say together."""
        if self.assert_no_artefacts and self.container_env_template:
            message = (
                "assert_no_artefacts is only meaningful with an empty "
                "container_env_template: a populated template changes the "
                "inputs the artefact name is built from"
            )
            raise ValueError(message)


@dataclasses.dataclass(slots=True)
class SimpleValidationTestCase:
    """Test case specification for simple workflow validation."""

    workflow: str
    job: str
    expected_patterns: list[tuple[str, str]]


@pytest.fixture
def artefact_dir(tmp_path: Path) -> Path:
    """Return a temporary directory for act artefacts."""
    return tmp_path / "act-artefacts"


def _run_act_and_get_logs(
    run: WorkflowRun,
    artefact_dir: Path,
    *,
    container_env: dict[str, str] | None = None,
    timeout: int = 300,
) -> str:
    """Run act with the given workflow specification and return logs.

    Parameters
    ----------
    run
        Workflow, event, and job specification.
    artefact_dir
        Directory to store artefacts.
    container_env
        Optional environment variables to pass into the act container.
    timeout
        Seconds act may run before the harness kills it.

    Returns
    -------
    str
        Combined stdout/stderr logs from the act run.
    """
    config = ActConfig(
        artefact_dir=artefact_dir, container_env=container_env, timeout=timeout
    )
    code, logs = run_act(run.workflow, run.event, run.job, config)
    assert code == 0, f"act failed:\n{logs}"
    return logs


def _assert_log_patterns(
    logs: str, patterns: list[tuple[str, str]], *, flags: int = 0
) -> None:
    """Assert that all regex patterns are found in logs.

    Parameters
    ----------
    logs
        Combined stdout/stderr from act execution.
    patterns
        List of (regex_pattern, error_message) tuples to assert.
    flags
        Optional regex flags (e.g., re.IGNORECASE).
    """
    for pattern, error_message in patterns:
        assert re.search(pattern, logs, flags), error_message


def _resolve_container_env(
    template: dict[str, str], temp_base_dir: Path
) -> dict[str, str]:
    """Resolve container env template, expanding @temp: prefixed paths."""
    resolved: dict[str, str] = {}
    for key, value in template.items():
        if value.startswith(_TEMP_PATH_PREFIX):
            relative_path = value.removeprefix(_TEMP_PATH_PREFIX)
            resolved[key] = str(temp_base_dir / relative_path)
        else:
            resolved[key] = value
    return resolved


@skip_unless_act
@skip_unless_workflow_tests
@pytest.mark.parametrize(
    "test_case",
    [
        pytest.param(
            EnvOverrideTestCase(
                workflow="test-export-cargo-metadata.yml",
                job="test-export-metadata",
                container_env_template={"INPUT_FIELDS": "name"},
                expected_patterns=[
                    (r'name["\s]*[:=]["\s]*\S+', "name= not found in logs"),
                    (r'version["\s]*[:=]', "version= not found in logs"),
                    (
                        r"env-overrides-verified=export-cargo-metadata",
                        "the env-override steps did not run",
                    ),
                ],
            ),
            id="export-cargo-metadata",
        ),
        pytest.param(
            EnvOverrideTestCase(
                workflow="test-stage-release-artefacts.yml",
                job="test-stage-artefacts",
                container_env_template={
                    "INPUT_CONFIG_FILE": "@temp:stage-workspace/test-staging.toml",
                    "INPUT_TARGET": "linux-x86_64",
                },
                expected_patterns=[
                    (
                        r'artifact[-_]dir["\s]*[:=]["\s]*\S+',
                        "artifact-dir not found or empty in logs",
                    ),
                    (
                        r'staged[-_]files["\s]*[:=]["\s]*\S+',
                        "staged-files not found or empty in logs",
                    ),
                    (
                        r"env-overrides-verified=stage-release-artefacts",
                        "the env-override steps did not run",
                    ),
                ],
            ),
            id="stage-release-artefacts",
        ),
        pytest.param(
            EnvOverrideTestCase(
                workflow="test-upload-release-assets.yml",
                job="test-upload-assets-dry-run",
                container_env_template={
                    "INPUT_RELEASE_TAG": "v9.9.9",
                    "INPUT_BIN_NAME": "test-app",
                    "INPUT_DIST_DIR": "@temp:release-assets-dist",
                    "INPUT_DRY_RUN": "true",
                },
                expected_patterns=[
                    (
                        r'uploaded[-_]count["\s]*[:=]["\s]*\d+',
                        "uploaded-count not found in logs",
                    ),
                    (
                        r'upload[-_]error["\s]*[:=]["\s]*false',
                        "upload-error=false not found in logs",
                    ),
                    (
                        r"env-overrides-verified=upload-release-assets",
                        "the env-override steps did not run",
                    ),
                ],
            ),
            id="upload-release-assets",
        ),
        pytest.param(
            EnvOverrideTestCase(
                workflow="test-generate-coverage.yml",
                job="test-generate-coverage-out-no-suffix",
                # Deliberately empty. The collision act causes needs nothing
                # injected: act exports every declared composite input into the
                # step environment under its dashed name, and the step's own
                # `env:` mapping supplied the underscored one, so a Cyclopts
                # `Env("INPUT_")` binding resolved one parameter from two
                # matching variables. Verified by running this case against the
                # state before the fix with the template empty -- it still
                # fails with "Parameter INPUT_ARTEFACT_NAME_SUFFIX specified
                # multiple times" -- and against the fix, where it passes. A
                # populated template would test act's `--env` plumbing rather
                # than the collision, and would hard-code a pair the workflow
                # no longer sets.
                container_env_template={},
                expected_patterns=[
                    (r'file["\s]*[:=]["\s]*\S+\.xml', "file= missing from logs"),
                    (r'format["\s]*[:=]["\s]*cobertura', "format= missing from logs"),
                    (
                        r'artefact[-_]name["\s]*[:=]["\s]*\S+',
                        "artefact-name= missing or empty in logs",
                    ),
                ],
                # This fixture is the lane's heaviest: it installs a Rust
                # toolchain and runs `cargo llvm-cov` on a cold runner. A
                # measured CI run was killed at the 300 s default while still
                # working, so it carries the same doubled budget the rustflags
                # fixture uses.
                timeout=600,
                assert_no_artefacts=True,
            ),
            id="generate-coverage-out-no-suffix",
        ),
    ],
)
def test_env_overrides_normalize_inputs(
    artefact_dir: Path,
    temp_base_dir: Path,
    test_case: EnvOverrideTestCase,
) -> None:
    """Container env vars override default workflow values via step outputs."""
    container_env = _resolve_container_env(
        test_case.container_env_template, temp_base_dir
    )
    logs = _run_act_and_get_logs(
        run=WorkflowRun(
            workflow=test_case.workflow, event="pull_request", job=test_case.job
        ),
        artefact_dir=artefact_dir,
        container_env=container_env,
        timeout=test_case.timeout,
    )

    _assert_log_patterns(logs, test_case.expected_patterns, flags=re.IGNORECASE)

    if test_case.assert_no_artefacts:
        # The harness creates `artefact_dir` before act starts, so its
        # existence proves nothing; what an upload adds is a subdirectory of
        # its own. An empty directory is therefore the pass condition, and a
        # populated one names both the failure and its likely cause.
        uploaded = sorted(
            entry.name for entry in artefact_dir.iterdir() if entry.is_dir()
        )
        assert not uploaded, (
            f"act uploaded {len(uploaded)} artefact payload(s) ({uploaded}) "
            "although env.ACT is true: either the workflow's publish-artefact "
            "gate stopped suppressing publication, or the gate never reached "
            "the archive step with the run variables the lane sets"
        )


@skip_unless_act
@skip_unless_workflow_tests
@pytest.mark.parametrize(
    "test_case",
    [
        pytest.param(
            SimpleValidationTestCase(
                workflow="test-install-whitaker.yml",
                job="install-whitaker",
                expected_patterns=[
                    (
                        r"whitaker_test_installer_path=.*whitaker-test-cargo/bin/whitaker-installer",
                        "Whitaker installer path not found in logs",
                    ),
                    (
                        r"whitaker_test_installation=complete",
                        "Whitaker installation completion not found in logs",
                    ),
                ],
            ),
            id="install-whitaker",
        ),
        pytest.param(
            SimpleValidationTestCase(
                workflow="test-install-whitaker.yml",
                job="install-whitaker-failure",
                expected_patterns=[
                    (
                        r"DF12_ACTION_V1 install-whitaker .* failure=installer",
                        "Missing bounded installer failure record",
                    ),
                    (
                        r"Whitaker installer failed.*exit-code=33",
                        "Whitaker failure annotation not found in logs",
                    ),
                    (
                        r"whitaker_test_failure_propagated=true",
                        "Whitaker failure propagation not found in logs",
                    ),
                ],
            ),
            id="install-whitaker-failure",
        ),
        pytest.param(
            SimpleValidationTestCase(
                workflow="test-stage-release-artefacts.yml",
                job="test-stage-artefacts",
                expected_patterns=[
                    (
                        r'artifact[-_]dir["\s]*[:=]["\s]*\S+',
                        "artifact-dir not found or empty in logs",
                    ),
                    (
                        r'staged[-_]files["\s]*[:=]["\s]*\S+',
                        "staged-files not found or empty in logs",
                    ),
                    (
                        r'powershell_help_dir["\s]*[:=]["\s]*\S+',
                        "powershell_help_dir not found or empty in logs",
                    ),
                    (
                        r'binstall[-_]archive[-_]path["\s]*[:=]["\s]*\S+\.tar\.gz',
                        "binstall-archive-path not found or empty in logs",
                    ),
                ],
            ),
            id="stage-release-artefacts",
        ),
        pytest.param(
            SimpleValidationTestCase(
                workflow="test-upload-release-assets.yml",
                job="test-upload-assets-dry-run",
                expected_patterns=[
                    (
                        r'uploaded[-_]count["\s]*[:=]["\s]*\d+',
                        "uploaded-count not found in logs",
                    ),
                    (
                        r'upload[-_]error["\s]*[:=]["\s]*false',
                        "upload-error=false not found in logs",
                    ),
                ],
            ),
            id="upload-release-assets-dry-run",
        ),
        pytest.param(
            SimpleValidationTestCase(
                workflow="test-rust-build-release-root-discovery.yml",
                job="test-action-setup-root",
                expected_patterns=[
                    (
                        r'ACTION_PATH["\s]*[:=]["\s]*\S+',
                        "ACTION_PATH not found in logs",
                    ),
                    (
                        r'REPO_ROOT["\s]*[:=]["\s]*\S+',
                        "REPO_ROOT not found in logs",
                    ),
                ],
            ),
            id="rust-build-release-root-discovery",
        ),
    ],
)
def test_simple_workflow_validation(
    artefact_dir: Path,
    test_case: SimpleValidationTestCase,
) -> None:
    """Validate workflow outputs match expected patterns."""
    logs = _run_act_and_get_logs(
        run=WorkflowRun(
            workflow=test_case.workflow,
            event="pull_request",
            job=test_case.job,
        ),
        artefact_dir=artefact_dir,
    )

    if test_case.workflow == "test-install-whitaker.yml":
        assert "Whitaker rolling assets::target=" not in logs, (
            "act must not depend on anonymous rolling release API requests"
        )
    _assert_log_patterns(logs, test_case.expected_patterns, flags=re.IGNORECASE)
    if test_case.job == "install-whitaker":
        assert "DF12_ACTION_V1 install-whitaker cache=" not in logs


@skip_unless_act
@skip_unless_workflow_tests
class TestDetermineReleaseModes:
    """Behavioural tests for the determine-release-modes action."""

    @pytest.mark.parametrize(
        ("event", "pattern", "description"),
        [
            (
                "workflow_call",
                r'dry[-_]run["\s]*[:=]["\s]*true',
                "Workflow call with dry-run input",
            ),
            (
                "pull_request",
                r'dry[-_]run["\s]*[:=]["\s]*true',
                "Pull request event defaults to dry-run mode",
            ),
            (
                "push",
                r'should[-_]publish["\s]*[:=]["\s]*true',
                "Push tag event enables publishing",
            ),
        ],
    )
    def test_release_mode_detection(
        self, artefact_dir: Path, event: str, pattern: str, description: str
    ) -> None:
        """Verify release mode outputs for different event types."""
        logs = _run_act_and_get_logs(
            run=WorkflowRun(
                workflow="test-determine-release-modes.yml",
                event=event,
                job="test-determine-modes",
            ),
            artefact_dir=artefact_dir,
        )

        _assert_log_patterns(
            logs,
            [(pattern, f"{description}: expected pattern not found in logs")],
            flags=re.IGNORECASE,
        )


@skip_unless_act
@skip_unless_workflow_tests
class TestExportCargoMetadata:
    """Behavioural tests for the export-cargo-metadata action."""

    def test_exports_cargo_metadata(self, artefact_dir: Path) -> None:
        """Action exports name and version from Cargo.toml."""
        logs = _run_act_and_get_logs(
            run=WorkflowRun(
                workflow="test-export-cargo-metadata.yml",
                event="pull_request",
                job="test-export-metadata",
            ),
            artefact_dir=artefact_dir,
        )

        # Verify metadata was exported with non-empty values
        _assert_log_patterns(
            logs,
            [
                (r'name["\s]*[:=]["\s]*\S+', "name= not found or empty in logs"),
                (r'version["\s]*[:=]["\s]*\S+', "version= not found or empty in logs"),
            ],
            flags=re.IGNORECASE,
        )


@skip_unless_act
@skip_unless_workflow_tests
class TestReportScheduledFailure:
    """Behavioural tests for the report-scheduled-failure action."""

    def test_declines_outside_a_schedule(self, artefact_dir: Path) -> None:
        """The action loads, and reports nothing for a pull request."""
        logs = _run_act_and_get_logs(
            run=WorkflowRun(
                workflow="test-report-scheduled-failure.yml",
                event="pull_request",
                job="test-report-scheduled-failure",
            ),
            artefact_dir=artefact_dir,
        )
        _assert_log_patterns(
            logs,
            [(r"action=not-scheduled issue-number=", "the action did not decline")],
        )
