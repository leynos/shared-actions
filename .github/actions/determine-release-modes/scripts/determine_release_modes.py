#!/usr/bin/env -S uv run --script
# fmt: off
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "syspath-hack>=0.4.0,<0.5.0",
# ]
# ///
# fmt: on

"""Derive release workflow modes for GitHub Actions.

The release workflow combines reusable invocations (``workflow_call``) with tag
pushes. This helper normalizes the event payload into the booleans the rest of
our workflow needs and emits them via ``GITHUB_OUTPUT``.

A manual ``workflow_dispatch`` is a rehearsal trigger. It is always a dry run,
never publishes, and uploads no workflow artefacts, whatever the caller asks
for: the dispatch itself is the request for non-publishing evidence. A
contradictory request is refused rather than silently ignored, so a maintainer
who asks a dispatch to publish learns immediately that the trigger cannot.

Examples
--------
Running the helper during a dry run disables publishing and workflow artefact
uploads::

    $ GITHUB_EVENT_NAME=workflow_call \
      GITHUB_EVENT_PATH=event.json \
      GITHUB_OUTPUT=outputs \
      python determine_release_modes.py

    $ cat outputs
    dry_run=true
    should_publish=false
    should_upload_workflow_artifacts=false
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses as dc
import json
import os
import typing as typ
from pathlib import Path

from syspath_hack import prepend_project_root

_SCRIPT_DIR = Path(__file__).resolve().parent

# Add project root for bool_utils import
prepend_project_root(start=_SCRIPT_DIR)

from bool_utils import coerce_bool

_INPUT_DRIVEN_EVENTS = {"workflow_call", "pull_request"}

#: A manual rehearsal. It is deliberately not input-driven: the event forces a
#: dry run, and inputs may only agree with that or be refused.
_DISPATCH_EVENT = "workflow_dispatch"


@dc.dataclass(frozen=True)
class ReleaseModes:
    """Aggregate release settings derived from the workflow event."""

    dry_run: bool
    should_publish: bool
    should_upload_workflow_artefacts: bool

    def to_output_mapping(self) -> dict[str, str]:
        """Serialize the release modes into ``GITHUB_OUTPUT`` assignments."""
        return {
            "dry_run": _format_bool(value=self.dry_run),
            "should_publish": _format_bool(value=self.should_publish),
            "should_upload_workflow_artifacts": _format_bool(
                value=self.should_upload_workflow_artefacts
            ),
        }


@dc.dataclass(frozen=True)
class ActionInputs:
    """Carry the composite action's optional mode overrides.

    The decision functions receive these values rather than reading the
    environment themselves, so a test supplies them explicitly and the entry
    point is the one place that reads the process environment. A field set to
    ``None`` means the environment override was absent; the event input then
    decides without the environment being read again.

    Parameters
    ----------
    dry_run
        The ``INPUT_DRY_RUN`` override, or ``None`` when it was absent.
    publish
        The ``INPUT_PUBLISH`` override, or ``None`` when it was absent.

    Examples
    --------
    >>> ActionInputs(dry_run="true", publish="").dry_run
    'true'
    """

    dry_run: str | None
    publish: str | None

    @classmethod
    def from_environment(cls) -> ActionInputs:
        """Read the two override variables the composite action exports.

        Returns
        -------
        ActionInputs
            The overrides as GitHub materialised them, with ``None`` for an
            absent variable.
        """
        return cls(
            dry_run=os.environ.get("INPUT_DRY_RUN"),
            publish=os.environ.get("INPUT_PUBLISH"),
        )


def _determine_dry_run(
    event_name: str,
    inputs: cabc.Mapping[str, typ.Any],
    overrides: ActionInputs,
) -> bool:
    """Determine the dry-run flag from the action override or event inputs."""
    input_dry_run = (overrides.dry_run or "").strip()
    dry_run_default = event_name == "pull_request"

    if input_dry_run:
        return coerce_bool(input_dry_run, default=dry_run_default)
    return coerce_bool(inputs.get("dry-run"), default=dry_run_default)


def _determine_should_publish(
    event_name: str,
    inputs: cabc.Mapping[str, typ.Any],
    overrides: ActionInputs,
    *,
    dry_run: bool,
) -> bool:
    """Determine the should-publish flag from event type and inputs."""
    if dry_run:
        return False
    if event_name == "push":
        return True

    input_publish = (overrides.publish or "").strip()
    if input_publish:
        return coerce_bool(input_publish, default=False)
    return coerce_bool(inputs.get("publish"), default=False)


def _require_dispatch_flag(
    *, name: str, source: str, value: object, expected: bool
) -> None:
    """Refuse a dispatch input that contradicts the forced dry run.

    An absent value (``None``) and an empty string both fall back to
    ``expected``, because GitHub materialises an omitted input as either. Any
    other value is coerced with the shared helper, so a malformed boolean
    propagates as the same ``ValueError`` the other events raise.

    Raises
    ------
    ValueError
        If the value is malformed, or parses to anything but ``expected``.
    """
    if coerce_bool(value, default=expected) is not expected:
        msg = (
            f"workflow_dispatch requires {name}={_format_bool(value=expected)} "
            f"from {source}, got {value!r}"
        )
        raise ValueError(msg)


def _validate_dispatch_request(
    event: cabc.Mapping[str, typ.Any], overrides: ActionInputs
) -> None:
    """Refuse a manual dispatch that asks to publish or skip the dry run.

    Both the action overrides and the event payload's ``inputs`` are checked.
    Unrelated inputs such as ``candidate-ref`` are ignored, so the rehearsal
    may select a candidate without affecting the forced modes.

    Raises
    ------
    ValueError
        If either source requests publication or a non-dry run, or carries a
        value that cannot be coerced to a boolean.
    """
    inputs = _extract_inputs(event, allow_null=True)
    _require_dispatch_flag(
        name="dry-run",
        source="the action input",
        value=overrides.dry_run,
        expected=True,
    )
    _require_dispatch_flag(
        name="dry-run",
        source="the event input",
        value=inputs.get("dry-run"),
        expected=True,
    )
    _require_dispatch_flag(
        name="publish",
        source="the action input",
        value=overrides.publish,
        expected=False,
    )
    _require_dispatch_flag(
        name="publish",
        source="the event input",
        value=inputs.get("publish"),
        expected=False,
    )


def _dispatch_modes(
    event: cabc.Mapping[str, typ.Any], overrides: ActionInputs
) -> ReleaseModes:
    """Return the forced modes of a validated manual dispatch."""
    _validate_dispatch_request(event, overrides)
    return ReleaseModes(
        dry_run=True,
        should_publish=False,
        should_upload_workflow_artefacts=False,
    )


def _event_modes(
    event_name: str,
    event: cabc.Mapping[str, typ.Any],
    overrides: ActionInputs,
) -> ReleaseModes:
    """Return the modes derived from a push, workflow call, or pull request."""
    inputs = _extract_inputs(event) if event_name in _INPUT_DRIVEN_EVENTS else {}
    dry_run = _determine_dry_run(event_name, inputs, overrides)
    should_publish = _determine_should_publish(
        event_name, inputs, overrides, dry_run=dry_run
    )
    return ReleaseModes(
        dry_run=dry_run,
        should_publish=should_publish,
        should_upload_workflow_artefacts=not dry_run,
    )


def determine_release_modes(
    event_name: str,
    event: cabc.Mapping[str, typ.Any],
    *,
    action_inputs: ActionInputs | None = None,
) -> ReleaseModes:
    """Derive release modes from a GitHub Actions event payload.

    Parameters
    ----------
    event_name
        The ``github.event_name`` value describing how the workflow was
        triggered.
    event
        The loaded JSON payload from ``GITHUB_EVENT_PATH``.
    action_inputs
        The composite action's optional mode overrides. When omitted, they are
        read once from the process environment, so direct callers and doctests
        keep working.

    Returns
    -------
    ReleaseModes
        A frozen dataclass describing whether the workflow is a dry run, should
        publish to a release, and may upload workflow artefacts.

    Raises
    ------
    ValueError
        If the ``event_name`` is unsupported, the event inputs contain values
        that cannot be coerced to booleans, or a ``workflow_dispatch`` asks to
        publish or skip its dry run.

    Examples
    --------
    A tag push always publishes and uploads artefacts::

        >>> determine_release_modes("push", {})  # doctest: +NORMALIZE_WHITESPACE
        ReleaseModes(dry_run=False, should_publish=True,
                     should_upload_workflow_artefacts=True)

    A dry-run workflow call disables publishing and artefact uploads::

        >>> determine_release_modes(  # doctest: +NORMALIZE_WHITESPACE
        ...     "workflow_call", {"inputs": {"dry-run": "true", "publish": "true"}}
        ... )
        ReleaseModes(dry_run=True, should_publish=False,
                     should_upload_workflow_artefacts=False)

    Pull request invocations default to dry-run mode, ensuring artefacts remain
    unpublished::

        >>> determine_release_modes(  # doctest: +NORMALIZE_WHITESPACE
        ...     "pull_request", {}
        ... )
        ReleaseModes(dry_run=True, should_publish=False,
                     should_upload_workflow_artefacts=False)

    A manual dispatch is always a non-publishing dry run, even when it selects a
    candidate::

        >>> determine_release_modes(  # doctest: +NORMALIZE_WHITESPACE
        ...     "workflow_dispatch", {"inputs": {"candidate-ref": "auto"}}
        ... )
        ReleaseModes(dry_run=True, should_publish=False,
                     should_upload_workflow_artefacts=False)
    """
    if event_name not in {"push", *_INPUT_DRIVEN_EVENTS, _DISPATCH_EVENT}:
        msg = f"Unsupported event '{event_name}' for release workflow"
        raise ValueError(msg)

    overrides = (
        action_inputs if action_inputs is not None else ActionInputs.from_environment()
    )

    if event_name == _DISPATCH_EVENT:
        return _dispatch_modes(event, overrides)
    return _event_modes(event_name, event, overrides)


def _require_env(var: str) -> str:
    """Return the value of an environment variable, raising if unset."""
    try:
        return os.environ[var]
    except KeyError as exc:
        msg = f"{var} environment variable must be set"
        raise RuntimeError(msg) from exc


def main() -> None:
    """Entry point for GitHub Actions steps."""
    event_name = _require_env("GITHUB_EVENT_NAME")
    event_path = Path(_require_env("GITHUB_EVENT_PATH")).resolve()
    output_path = Path(_require_env("GITHUB_OUTPUT"))
    event_payload = _load_event(event_path)

    modes = determine_release_modes(
        event_name,
        event_payload,
        action_inputs=ActionInputs.from_environment(),
    )
    _write_outputs(output_path, modes)

    print(f"Release modes: {modes}")


def _load_event(event_path: Path) -> dict[str, typ.Any]:
    """Load the JSON payload for the triggering event."""
    if not event_path.exists():
        return {}
    with event_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _extract_inputs(
    event: cabc.Mapping[str, typ.Any], *, allow_null: bool = False
) -> cabc.Mapping[str, typ.Any]:
    """Extract workflow inputs, tolerating absent payloads.

    A manual dispatch may carry ``"inputs": null``; when ``allow_null`` is set
    that and an absent key both mean no inputs. Any other non-mapping value is
    refused, and only a dispatch treats a null container as no inputs: the
    input-driven events continue to reject it as they did before dispatch
    support existed.
    """
    inputs = event.get("inputs", {})
    if inputs is None and allow_null:
        return {}
    if isinstance(inputs, cabc.Mapping):
        return inputs
    msg = "workflow inputs must be a mapping"
    raise ValueError(msg)


def _format_bool(*, value: bool) -> str:
    """Convert ``bool`` values into the lowercase strings Actions expects."""
    return "true" if value else "false"


def _write_outputs(output_path: Path, modes: ReleaseModes) -> None:
    """Append release mode outputs for the surrounding workflow."""
    mapping = modes.to_output_mapping()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8") as handle:
        for key, value in mapping.items():
            handle.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
