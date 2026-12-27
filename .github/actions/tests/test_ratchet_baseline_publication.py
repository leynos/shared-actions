"""Exercise the real baseline-save and hand-over decisions for pull requests.

The cache save steps in ``generate-coverage`` and ``ratchet-coverage`` decide
whether a run may publish a baseline. A pull request must never replace the
baseline it is compared against, including when a caller sets
``publish-baseline: always``. These tests load the shipped manifests, run the
real save step conditions through the composite fragment harness, and replace
only the ``uses: actions/cache/save`` sink with a local recording stub. The
hand-over decision in ``generate-coverage`` is held to the same boundary: only
a successful push to the trunk may collect a figure for the split publisher.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ
from pathlib import Path

import pytest
import yaml

from composite_fragments import (
    ActionContext,
    CompositeStep,
    FragmentEnvironment,
    ambient_env,
    bash_file_path,
    require_posix_host,
    run_lifecycle,
)

ACTIONS_ROOT = Path(__file__).resolve().parents[1]
SAVE_STEPS = {
    "generate-coverage": "Save baselines",
    "ratchet-coverage": "Save baseline",
}
HANDOVER_STEP = "Collect baseline hand-over"
SINK_ENV = "BASELINE_CACHE_SINK"

require_posix_host()


@dc.dataclass(frozen=True)
class Decision:
    """One run's event, inputs, and whether the stub sink recorded a write."""

    publish_baseline: str = "auto"
    event_name: str = "push"
    ref: str = "refs/heads/main"
    succeeded: bool = True
    with_ratchet: str = "true"
    build_only: str = "false"
    baseline_artefact_name: str = "coverage-handover"


def _manifest(action: str) -> dict[str, typ.Any]:
    """Return the parsed manifest for *action*."""
    path = ACTIONS_ROOT / action / "action.yml"
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), f"{path} must parse to a mapping"
    return loaded


def _step(action: str, step_name: str) -> CompositeStep:
    """Return the single named step from *action*'s manifest."""
    matches = [
        step
        for step in _manifest(action)["runs"]["steps"]
        if step.get("name") == step_name
    ]
    assert len(matches) == 1, f"{action}: expected one {step_name!r} step"
    return typ.cast("CompositeStep", matches[0])


def _inputs(action: str, decision: Decision) -> dict[str, str]:
    """Return declared defaults with the decision's caller inputs applied."""
    declared = _manifest(action)["inputs"]
    inputs = {name: str(spec.get("default", "")) for name, spec in declared.items()}
    if "publish-baseline" in inputs:
        inputs["publish-baseline"] = decision.publish_baseline
    if "with-ratchet" in inputs:
        inputs["with-ratchet"] = decision.with_ratchet
    if "build-only" in inputs:
        inputs["build-only"] = decision.build_only
    if "baseline-artefact-name" in inputs:
        inputs["baseline-artefact-name"] = decision.baseline_artefact_name
    return inputs


def _stub_step(step: CompositeStep) -> CompositeStep:
    """Replace a ``uses:`` sink with a local recording fragment."""
    curated = dict(step)
    curated.pop("uses", None)
    curated.pop("with", None)
    curated["run"] = 'printf "executed\\n" >> "$' + SINK_ENV + '"'
    curated["shell"] = "bash"
    return typ.cast("CompositeStep", curated)


def _step_runs(tmp_path: Path, action: str, step_name: str, decision: Decision) -> bool:
    """Evaluate one manifest step against *decision* and observe its sink."""
    sink = tmp_path / "cache-sink"
    base_env = {
        key: value
        for key, value in ambient_env().items()
        if not key.startswith("INPUT_")
    }
    base_env[SINK_ENV] = bash_file_path(sink)
    context = ActionContext(
        inputs=_inputs(action, decision),
        runner_os="Linux",
        runner_arch="X64",
        action_path=str(ACTIONS_ROOT / action),
        github_event_name=decision.event_name,
        github_ref=decision.ref,
        succeeded=decision.succeeded,
    )
    result = run_lifecycle(
        [_stub_step(_step(action, step_name))],
        context,
        FragmentEnvironment(
            base_env=base_env,
            cwd=tmp_path,
            output_dir=tmp_path / "out",
        ),
    )
    assert result.returncode == 0, result.stderr
    executed = sink.exists() and sink.read_text(encoding="utf-8") == "executed\n"
    assert list(result.executed()) == ([step_name] if executed else []), (
        f"{action}: sink observation disagrees with the lifecycle's executed steps: "
        f"{result.executed()}"
    )
    return executed


@pytest.mark.parametrize("action", sorted(SAVE_STEPS))
@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        pytest.param(
            Decision(publish_baseline="auto", event_name="pull_request"),
            False,
            id="pr-default",
        ),
        pytest.param(
            Decision(publish_baseline="always", event_name="pull_request"),
            False,
            id="pr-always",
        ),
        pytest.param(
            Decision(publish_baseline="auto", event_name="pull_request_target"),
            False,
            id="pr-target-default",
        ),
        pytest.param(
            Decision(publish_baseline="always", event_name="pull_request_target"),
            False,
            id="pr-target-always",
        ),
        pytest.param(
            Decision(publish_baseline="auto", event_name="push"),
            True,
            id="auto-trunk-push",
        ),
        pytest.param(
            Decision(
                publish_baseline="auto",
                event_name="push",
                ref="refs/heads/feature",
            ),
            False,
            id="auto-feature-push",
        ),
        pytest.param(
            Decision(
                publish_baseline="auto",
                event_name="workflow_dispatch",
            ),
            False,
            id="auto-dispatch",
        ),
        pytest.param(
            Decision(
                publish_baseline="always",
                event_name="workflow_dispatch",
            ),
            True,
            id="always-trunk-dispatch",
        ),
        pytest.param(
            Decision(event_name="push", succeeded=False),
            False,
            id="failed-trunk-push",
        ),
    ],
)
def test_the_baseline_save_excludes_pull_request_events(
    tmp_path: Path, action: str, decision: Decision, *, expected: bool
) -> None:
    """Pull-request events never publish, even with ``always``."""
    saved = _step_runs(tmp_path, action, SAVE_STEPS[action], decision)

    assert saved is expected, f"{action}: {decision} saved={saved}, expected {expected}"


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        pytest.param(
            Decision(with_ratchet="false"),
            False,
            id="ratchet-disabled",
        ),
        pytest.param(
            Decision(build_only="true"),
            False,
            id="build-only",
        ),
        pytest.param(
            Decision(publish_baseline="never"),
            False,
            id="never",
        ),
        pytest.param(
            Decision(publish_baseline="always", with_ratchet="false"),
            False,
            id="always-ratchet-disabled",
        ),
        pytest.param(
            Decision(publish_baseline="always", build_only="true"),
            False,
            id="always-build-only",
        ),
    ],
)
def test_generate_coverage_excludes_disabled_baseline_runs(
    tmp_path: Path, decision: Decision, *, expected: bool
) -> None:
    """Disabled, build-only, and ``never`` runs cannot write the baseline."""
    saved = _step_runs(
        tmp_path, "generate-coverage", SAVE_STEPS["generate-coverage"], decision
    )

    assert saved is expected, (
        f"generate-coverage: {decision} saved={saved}, expected {expected}"
    )


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        pytest.param(
            Decision(publish_baseline="never", event_name="push"),
            True,
            id="successful-trunk-push",
        ),
        # A job that saves in place can also feed a publisher on a runner
        # with a different cache store.
        pytest.param(
            Decision(publish_baseline="auto", event_name="push"),
            True,
            id="trunk-push-that-also-saves-in-place",
        ),
        pytest.param(
            Decision(publish_baseline="always", event_name="push"),
            True,
            id="trunk-push-that-always-saves",
        ),
        pytest.param(
            Decision(publish_baseline="always", event_name="pull_request"),
            False,
            id="pull-request-that-always-saves",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="pull_request",
            ),
            False,
            id="pull-request",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="pull_request_target",
            ),
            False,
            id="pull-request-target",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="workflow_dispatch",
            ),
            False,
            id="dispatch",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="push",
                ref="refs/heads/feature",
            ),
            False,
            id="feature-push",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="push",
                succeeded=False,
            ),
            False,
            id="failed-trunk-push",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="push",
                build_only="true",
            ),
            False,
            id="build-only",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="push",
                with_ratchet="false",
            ),
            False,
            id="ratchet-disabled",
        ),
        pytest.param(
            Decision(
                publish_baseline="never",
                event_name="push",
                baseline_artefact_name="",
            ),
            False,
            id="unnamed-artefact",
        ),
    ],
)
def test_generate_coverage_handover_stays_on_a_successful_trunk_push(
    tmp_path: Path, decision: Decision, *, expected: bool
) -> None:
    """Only a successful trunk push may hand a coverage figure to the publisher."""
    ran = _step_runs(tmp_path, "generate-coverage", HANDOVER_STEP, decision)

    assert ran is expected, (
        f"generate-coverage hand-over: {decision} ran={ran}, expected {expected}"
    )
