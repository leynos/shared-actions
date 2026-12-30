"""Validate bounded heavy-lane observations without running consumer commands."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    from workflow_scripts.execution_evidence import ExecutionEvidence


@dc.dataclass(frozen=True, slots=True)
class Budget:
    """Describe nested verification time limits in whole seconds.

    Attributes
    ----------
    case, shrink, process, step, job, reserve : int
        Execution limits and combined setup and evidence upload allowance.
    """

    case: int
    shrink: int
    process: int
    step: int
    job: int
    reserve: int

    def __post_init__(self) -> None:
        """Reject impossible limits before provisioning a runner workload."""
        seconds = dc.astuple(self)
        if set(map(type, seconds)) != {int} or min(seconds) <= 0:
            msg = "budgets must use positive whole seconds"
            raise ValueError(msg)
        if not self.case + self.shrink <= self.process < self.step:
            msg = "case and shrink must fit the process with step headroom"
            raise ValueError(msg)
        if self.step + self.reserve > self.job:
            msg = "job lacks setup and upload headroom"
            raise ValueError(msg)


@dc.dataclass(frozen=True, slots=True)
class Observation:
    """Record a bounded observation separately from the tool's exit status.

    Attributes
    ----------
    inventory : ExecutionEvidence
        Independent requested identifiers and observed terminal results.
    controls : frozenset[str]
        Expected rejections declared before execution.
    interrupted : bool
        True for timeout or cancellation even after the last result.
    """

    inventory: ExecutionEvidence
    controls: frozenset[str] = frozenset()
    interrupted: bool = False


def verify(observation: Observation) -> None:
    """Check positive execution and deliberate negative controls.

    Raises
    ------
    ValueError
        On incomplete evidence or a result of the wrong polarity.
    """
    if observation.interrupted:
        msg = "partial execution requires replay"
        raise ValueError(msg)
    requested = set(observation.inventory.expected_ids)
    if not requested - observation.controls or not observation.controls <= requested:
        msg = "require positive work and known controls"
        raise ValueError(msg)
    observation.inventory.validate(allowed={"passed", "rejected"})
    _verify_polarity(observation)


def _verify_polarity(observation: Observation) -> None:
    """Only deliberate controls may be rejected."""
    for identifier, result in observation.inventory.outcomes:
        if (identifier in observation.controls) != (result == "rejected"):
            msg = f"unexpected verification result for {identifier}"
            raise ValueError(msg)


@dc.dataclass(frozen=True, slots=True)
class FuzzProgress:
    """Identify artefacts that can safely be harvested after fuzzing.

    Attributes
    ----------
    image_id : str or None
        Local immutable image identifier returned by a successful build.
    probe_passed : bool
        Whether a bounded probe actually ran inside that image.
    iterations : int
        Number of iterations observed from the actual fuzz engine.
    crashes : tuple[str, ...]
        Confirmed crash artefact identifiers.
    """

    image_id: str | None
    probe_passed: bool
    iterations: int
    crashes: tuple[str, ...]

    @property
    def started(self) -> bool:
        """Return whether the engine ran inside a probed image."""
        return all((self.image_id, self.probe_passed, self.iterations > 0))

    def harvest(self) -> tuple[str, ...]:
        """Select confirmed crashes only after the engine started.

        Returns
        -------
        tuple[str, ...]
            Crash identifiers eligible for local image triage.
        """
        if self.started:
            return self.crashes
        return ()


@dc.dataclass(frozen=True, slots=True)
class Checkpoint:
    """Retain a replayable snapshot of one bounded lane.

    Attributes
    ----------
    source_sha, configuration_digest, tool : str
        Revision, execution policy fingerprint and versioned tool identity.
    budget : Budget
        Validated time limits.
    observation : Observation
        Requested work and results seen so far.
    elapsed_seconds : int
        Elapsed wall time observed by the caller.
    replay : str
        Bounded seed or harness reference, never a command to execute.
    reason : str
        Terminal cause or progress phase.
    """

    source_sha: str
    configuration_digest: str
    tool: str
    budget: Budget
    observation: Observation
    elapsed_seconds: int
    replay: str
    reason: str

    def record(self) -> dict[str, object]:
        """Build a versioned record without treating incomplete work as green.

        Returns
        -------
        dict[str, object]
            A JSON-compatible checkpoint with explicit completion state.
        """
        state = "complete"
        try:
            verify(self.observation)
        except ValueError:
            state = "partial" if self.observation.interrupted else "failed"
        return {
            "schema_version": 1,
            "source_sha": self.source_sha,
            "configuration_digest": self.configuration_digest,
            "tool": self.tool,
            "bounds": dc.asdict(self.budget),
            "expected_ids": self.observation.inventory.expected_ids,
            "outcomes": self.observation.inventory.outcomes,
            "controls": sorted(self.observation.controls),
            "elapsed_seconds": self.elapsed_seconds,
            "replay": self.replay,
            "reason": self.reason,
            "status": state,
        }
