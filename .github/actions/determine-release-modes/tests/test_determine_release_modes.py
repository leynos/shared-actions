"""Tests for the ``determine-release-modes`` action script."""

from __future__ import annotations

import importlib.util
import json
import sys
import typing as typ
from types import ModuleType

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from syspath_hack import prepend_to_syspath

if typ.TYPE_CHECKING:
    from pathlib import Path as PathType

from pathlib import Path

MODULE_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "determine_release_modes.py"
)
SCRIPT_DIR = MODULE_PATH.parent
prepend_to_syspath(SCRIPT_DIR)

spec = importlib.util.spec_from_file_location(
    "determine_release_modes_module", MODULE_PATH
)
if spec is None or spec.loader is None:  # pragma: no cover - defensive import guard
    message = "Unable to load determine_release_modes module for testing"
    raise RuntimeError(message)
module = importlib.util.module_from_spec(spec)
if not isinstance(module, ModuleType):  # pragma: no cover - importlib contract
    message = "module_from_spec did not return a ModuleType"
    raise TypeError(message)
sys.modules[spec.name] = module
spec.loader.exec_module(module)  # type: ignore[misc]
drm = module


class TestDetermineReleaseModes:
    """Tests for the determine_release_modes function."""

    def test_push_event_publishes_by_default(self) -> None:
        """Tag pushes default to publishing and uploading artefacts."""
        result = drm.determine_release_modes("push", {})

        assert result.dry_run is False
        assert result.should_publish is True
        assert result.should_upload_workflow_artefacts is True

    def test_pull_request_defaults_to_dry_run(self) -> None:
        """Pull requests default to dry-run mode."""
        result = drm.determine_release_modes("pull_request", {})

        assert result.dry_run is True
        assert result.should_publish is False
        assert result.should_upload_workflow_artefacts is False

    def test_workflow_call_respects_inputs(self) -> None:
        """Workflow calls respect the provided inputs."""
        event = {"inputs": {"dry-run": "false", "publish": "true"}}
        result = drm.determine_release_modes("workflow_call", event)

        assert result.dry_run is False
        assert result.should_publish is True
        assert result.should_upload_workflow_artefacts is True

    def test_workflow_call_defaults_to_non_dry_run(self) -> None:
        """Workflow calls default to non-dry-run when not specified."""
        result = drm.determine_release_modes("workflow_call", {})

        assert result.dry_run is False
        assert result.should_publish is False
        assert result.should_upload_workflow_artefacts is True

    def test_workflow_call_dry_run_disables_publish(self) -> None:
        """Dry-run mode disables publishing even if requested."""
        event = {"inputs": {"dry-run": "true", "publish": "true"}}
        result = drm.determine_release_modes("workflow_call", event)

        assert result.dry_run is True
        assert result.should_publish is False
        assert result.should_upload_workflow_artefacts is False

    def test_unsupported_event_raises_error(self) -> None:
        """Unsupported event types raise ValueError."""
        with pytest.raises(ValueError, match="Unsupported event"):
            drm.determine_release_modes("schedule", {})

    def test_input_override_dry_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """INPUT_DRY_RUN environment variable overrides event inputs."""
        monkeypatch.setenv("INPUT_DRY_RUN", "true")
        event = {"inputs": {"dry-run": "false"}}

        result = drm.determine_release_modes("workflow_call", event)

        assert result.dry_run is True
        assert result.should_publish is False

    def test_input_override_publish(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """INPUT_PUBLISH environment variable overrides event inputs."""
        monkeypatch.setenv("INPUT_PUBLISH", "true")
        event = {"inputs": {"publish": "false"}}

        result = drm.determine_release_modes("workflow_call", event)

        assert result.should_publish is True

    def test_input_override_publish_on_push(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Push events always publish regardless of INPUT_PUBLISH override."""
        monkeypatch.setenv("INPUT_PUBLISH", "false")

        result = drm.determine_release_modes("push", {})

        # Push events always publish
        assert result.should_publish is True


def _assert_forced_modes(result: drm.ReleaseModes, context: str) -> None:
    """Assert the forced dispatch modes, naming the input context on failure."""
    assert result.dry_run is True, f"dispatch must be a dry run; {context}"
    assert result.should_publish is False, f"dispatch must not publish; {context}"
    assert result.should_upload_workflow_artefacts is False, (
        f"dispatch must not upload artefacts; {context}"
    )


class TestWorkflowDispatch:
    """Manual dispatch is a forced dry run that refuses contradictions."""

    @pytest.fixture(autouse=True)
    def clear_dispatch_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Remove the action overrides so each case names only its own inputs."""
        monkeypatch.delenv("INPUT_DRY_RUN", raising=False)
        monkeypatch.delenv("INPUT_PUBLISH", raising=False)

    def test_dispatch_forces_a_dry_run_without_inputs(self) -> None:
        """A bare dispatch disables publishing and artefact uploads."""
        result = drm.determine_release_modes("workflow_dispatch", {})

        _assert_forced_modes(result, "no inputs")

    def test_dispatch_accepts_compatible_inputs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Inputs that agree with the forced modes are accepted in both sources."""
        monkeypatch.setenv("INPUT_DRY_RUN", "true")
        monkeypatch.setenv("INPUT_PUBLISH", "false")
        event = {"inputs": {"dry-run": "true", "publish": "false"}}

        result = drm.determine_release_modes("workflow_dispatch", event)

        _assert_forced_modes(result, "compatible inputs")

    @pytest.mark.parametrize(
        ("variable", "value"),
        [
            pytest.param("INPUT_DRY_RUN", "false", id="dry-run-disabled"),
            pytest.param("INPUT_PUBLISH", "true", id="publish-requested"),
        ],
    )
    def test_dispatch_refuses_a_contradictory_action_input(
        self,
        monkeypatch: pytest.MonkeyPatch,
        variable: str,
        value: str,
    ) -> None:
        """A dispatch cannot disable its dry run or request publication."""
        monkeypatch.setenv(variable, value)

        with pytest.raises(ValueError, match="workflow_dispatch requires"):
            drm.determine_release_modes("workflow_dispatch", {})

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            pytest.param("dry-run", "false", id="dry-run-disabled"),
            pytest.param("dry-run", False, id="dry-run-disabled-boolean"),
            pytest.param("publish", "true", id="publish-requested"),
            pytest.param("publish", True, id="publish-requested-boolean"),
        ],
    )
    def test_dispatch_refuses_a_contradictory_event_input(
        self, name: str, value: object
    ) -> None:
        """A dispatch event payload cannot contradict the forced modes."""
        with pytest.raises(ValueError, match="workflow_dispatch requires"):
            drm.determine_release_modes("workflow_dispatch", {"inputs": {name: value}})

    @pytest.mark.parametrize("source", ["action", "event"])
    def test_dispatch_refuses_a_malformed_boolean(
        self, monkeypatch: pytest.MonkeyPatch, source: str
    ) -> None:
        """A value that is not boolean-like fails whichever source carries it."""
        event: dict[str, dict[str, str]] = {}
        if source == "action":
            monkeypatch.setenv("INPUT_DRY_RUN", "maybe")
        else:
            event = {"inputs": {"publish": "maybe"}}

        with pytest.raises(ValueError, match="Cannot interpret"):
            drm.determine_release_modes("workflow_dispatch", event)

    def test_dispatch_accepts_a_null_inputs_container(self) -> None:
        """A dispatch payload may carry a null inputs container."""
        result = drm.determine_release_modes("workflow_dispatch", {"inputs": None})

        _assert_forced_modes(result, "null inputs")

    def test_dispatch_ignores_unrelated_inputs(self) -> None:
        """A candidate selection does not affect the forced modes."""
        event = {
            "inputs": {
                "candidate-ref": "v0.1.0-rc2",
                "dry-run": "",
                "publish": None,
            }
        }

        result = drm.determine_release_modes("workflow_dispatch", event)

        _assert_forced_modes(result, "unrelated inputs")

    def test_main_writes_the_forced_modes_for_dispatch(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: PathType
    ) -> None:
        """The entry point emits the string outputs the workflow reads."""
        _, output_file = _setup_github_env(
            monkeypatch,
            tmp_path,
            "workflow_dispatch",
            {"inputs": {"candidate-ref": "auto"}},
        )

        drm.main()

        contents = output_file.read_text(encoding="utf-8").splitlines()
        assert "dry_run=true" in contents, f"dispatch outputs: {contents!r}"
        assert "should_publish=false" in contents, f"dispatch outputs: {contents!r}"
        assert "should_upload_workflow_artifacts=false" in contents, (
            f"dispatch outputs: {contents!r}"
        )


#: Every value an override may carry in this finite contract: absent, empty,
#: the accepted spelling, and the contradictory spelling.
_DISPATCH_FLAG_VALUES = [None, "", "true", "false"]


@given(
    action_dry_run=st.sampled_from(_DISPATCH_FLAG_VALUES),
    action_publish=st.sampled_from(_DISPATCH_FLAG_VALUES),
    event_dry_run=st.sampled_from(_DISPATCH_FLAG_VALUES),
    event_publish=st.sampled_from(_DISPATCH_FLAG_VALUES),
)
@settings(max_examples=256)
def test_dispatch_modes_follow_the_compatibility_of_every_input_combination(
    action_dry_run: str | None,
    action_publish: str | None,
    event_dry_run: str | None,
    event_publish: str | None,
) -> None:
    """Force the modes exactly when every override agrees with the dispatch.

    The domain is finite (four values in each of four positions), so the
    property samples compatible and contradictory combinations across every
    position: compatible inputs return the forced modes, and any contradictory
    spelling raises instead of being silently overridden.
    """
    event_inputs = {
        name: value
        for name, value in (
            ("dry-run", event_dry_run),
            ("publish", event_publish),
        )
        if value is not None
    }
    event = {"inputs": event_inputs}
    action_inputs = drm.ActionInputs(dry_run=action_dry_run, publish=action_publish)
    compatible = (
        action_dry_run in {None, "", "true"}
        and event_dry_run in {None, "", "true"}
        and action_publish in {None, "", "false"}
        and event_publish in {None, "", "false"}
    )

    if not compatible:
        with pytest.raises(ValueError, match="workflow_dispatch requires"):
            drm.determine_release_modes(
                "workflow_dispatch", event, action_inputs=action_inputs
            )
        return

    result = drm.determine_release_modes(
        "workflow_dispatch", event, action_inputs=action_inputs
    )

    context = (
        f"action dry-run={action_dry_run!r}, action publish={action_publish!r}, "
        f"event dry-run={event_dry_run!r}, event publish={event_publish!r}"
    )
    _assert_forced_modes(result, context)


class TestReleaseModes:
    """Tests for the ReleaseModes dataclass."""

    def test_to_output_mapping(self) -> None:
        """Output mapping serializes booleans as lowercase strings."""
        modes = drm.ReleaseModes(
            dry_run=True,
            should_publish=False,
            should_upload_workflow_artefacts=False,
        )
        mapping = modes.to_output_mapping()

        assert mapping == {
            "dry_run": "true",
            "should_publish": "false",
            "should_upload_workflow_artifacts": "false",
        }

    def test_to_output_mapping_all_true(self) -> None:
        """Output mapping handles all-true values."""
        modes = drm.ReleaseModes(
            dry_run=False,
            should_publish=True,
            should_upload_workflow_artefacts=True,
        )
        mapping = modes.to_output_mapping()

        assert mapping == {
            "dry_run": "false",
            "should_publish": "true",
            "should_upload_workflow_artifacts": "true",
        }


class TestExtractInputs:
    """Tests for the _extract_inputs helper function."""

    def test_returns_inputs_from_event(self) -> None:
        """Inputs are extracted from the event payload."""
        event = {"inputs": {"dry-run": "true", "publish": "false"}}
        result = drm._extract_inputs(event)

        assert result == {"dry-run": "true", "publish": "false"}

    def test_returns_empty_dict_for_missing_inputs(self) -> None:
        """Missing inputs key returns empty dict."""
        result = drm._extract_inputs({})

        assert result == {}

    def test_returns_empty_dict_for_null_inputs_when_allowed(self) -> None:
        """A null dispatch inputs container means no inputs."""
        result = drm._extract_inputs({"inputs": None}, allow_null=True)

        assert result == {}, f"null inputs should read as none, got {result!r}"

    def test_refuses_null_inputs_by_default(self) -> None:
        """The other events keep refusing a null inputs container."""
        with pytest.raises(ValueError, match="must be a mapping"):
            drm._extract_inputs({"inputs": None})

    def test_raises_for_non_mapping_inputs(self) -> None:
        """Non-mapping inputs raise ValueError."""
        with pytest.raises(ValueError, match="must be a mapping"):
            drm._extract_inputs({"inputs": "not-a-dict"})

    @pytest.mark.parametrize("event_name", ["workflow_call", "pull_request"])
    def test_null_inputs_are_refused_for_input_driven_events(
        self, event_name: str
    ) -> None:
        """Workflow calls and pull requests keep rejecting a null container."""
        with pytest.raises(ValueError, match="must be a mapping"):
            drm.determine_release_modes(event_name, {"inputs": None})


def _setup_github_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: PathType,
    event_name: str,
    event_data: dict[str, typ.Any] | None = None,
) -> tuple[PathType, PathType]:
    """Set up GITHUB_* environment variables and return (event_file, output_file)."""
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event_data or {}), encoding="utf-8")
    output_file = tmp_path / "outputs"

    monkeypatch.setenv("GITHUB_EVENT_NAME", event_name)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    return event_file, output_file


class TestMain:
    """Tests for the main entry point."""

    @pytest.mark.parametrize(
        ("env_setup", "missing_var"),
        [
            pytest.param(
                {},
                "GITHUB_EVENT_NAME",
                id="missing_event_name",
            ),
            pytest.param(
                {"GITHUB_EVENT_NAME": "push"},
                "GITHUB_EVENT_PATH",
                id="missing_event_path",
            ),
        ],
    )
    def test_main_requires_env_vars(
        self,
        monkeypatch: pytest.MonkeyPatch,
        env_setup: dict[str, str],
        missing_var: str,
    ) -> None:
        """Missing required environment variables raise RuntimeError."""
        for var in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH", "GITHUB_OUTPUT"):
            monkeypatch.delenv(var, raising=False)
        for key, value in env_setup.items():
            monkeypatch.setenv(key, value)

        with pytest.raises(RuntimeError, match=missing_var):
            drm.main()

    def test_main_requires_github_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: PathType
    ) -> None:
        """Missing GITHUB_OUTPUT raises RuntimeError."""
        event_file = tmp_path / "event.json"
        event_file.write_text("{}", encoding="utf-8")

        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

        with pytest.raises(RuntimeError, match="GITHUB_OUTPUT"):
            drm.main()

    def test_main_writes_outputs(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: PathType,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Main function writes outputs to GITHUB_OUTPUT."""
        _, output_file = _setup_github_env(monkeypatch, tmp_path, "push")

        drm.main()

        contents = output_file.read_text(encoding="utf-8").splitlines()
        assert "dry_run=false" in contents
        assert "should_publish=true" in contents
        assert "should_upload_workflow_artifacts=true" in contents

        captured = capsys.readouterr()
        assert "Release modes:" in captured.out

    def test_main_with_workflow_call_event(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: PathType,
    ) -> None:
        """Main handles workflow_call events with inputs."""
        event_data = {"inputs": {"dry-run": "true", "publish": "false"}}
        _, output_file = _setup_github_env(
            monkeypatch, tmp_path, "workflow_call", event_data
        )

        drm.main()

        contents = output_file.read_text(encoding="utf-8").splitlines()
        assert "dry_run=true" in contents
        assert "should_publish=false" in contents
        assert "should_upload_workflow_artifacts=false" in contents

    def test_main_handles_missing_event_file(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: PathType,
    ) -> None:
        """Main handles missing event file gracefully."""
        event_file = tmp_path / "nonexistent.json"
        output_file = tmp_path / "outputs"

        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
        monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))

        drm.main()

        # Should still work with empty event payload
        contents = output_file.read_text(encoding="utf-8").splitlines()
        assert "dry_run=false" in contents


class TestFormatBool:
    """Tests for the _format_bool helper function."""

    def test_formats_true(self) -> None:
        """True is formatted as lowercase 'true'."""
        assert drm._format_bool(value=True) == "true"

    def test_formats_false(self) -> None:
        """False is formatted as lowercase 'false'."""
        assert drm._format_bool(value=False) == "false"


class TestLoadEvent:
    """Tests for the _load_event helper function."""

    def test_loads_json_file(self, tmp_path: PathType) -> None:
        """JSON file is loaded correctly."""
        event_file = tmp_path / "event.json"
        event_file.write_text('{"inputs": {"key": "value"}}', encoding="utf-8")

        result = drm._load_event(event_file)

        assert result == {"inputs": {"key": "value"}}

    def test_returns_empty_dict_for_missing_file(self, tmp_path: PathType) -> None:
        """Missing file returns empty dict."""
        event_file = tmp_path / "nonexistent.json"

        result = drm._load_event(event_file)

        assert result == {}


class TestWriteOutputs:
    """Tests for the _write_outputs helper function."""

    def test_writes_outputs_to_file(self, tmp_path: PathType) -> None:
        """Outputs are written to the specified file."""
        output_file = tmp_path / "outputs"
        modes = drm.ReleaseModes(
            dry_run=True,
            should_publish=False,
            should_upload_workflow_artefacts=False,
        )

        drm._write_outputs(output_file, modes)

        contents = output_file.read_text(encoding="utf-8").splitlines()
        assert "dry_run=true" in contents
        assert "should_publish=false" in contents
        assert "should_upload_workflow_artifacts=false" in contents

    def test_creates_parent_directories(self, tmp_path: PathType) -> None:
        """Parent directories are created if needed."""
        output_file = tmp_path / "subdir" / "outputs"
        modes = drm.ReleaseModes(
            dry_run=False,
            should_publish=True,
            should_upload_workflow_artefacts=True,
        )

        drm._write_outputs(output_file, modes)

        assert output_file.exists()

    def test_appends_to_existing_file(self, tmp_path: PathType) -> None:
        """Outputs are appended to existing file."""
        output_file = tmp_path / "outputs"
        output_file.write_text("existing=value\n", encoding="utf-8")
        modes = drm.ReleaseModes(
            dry_run=True,
            should_publish=False,
            should_upload_workflow_artefacts=False,
        )

        drm._write_outputs(output_file, modes)

        contents = output_file.read_text(encoding="utf-8")
        assert "existing=value" in contents
        assert "dry_run=true" in contents
