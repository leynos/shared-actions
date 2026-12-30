"""Percentage validation and coverage policy for both ratchet actions."""

import math
import typing as typ
from decimal import Decimal, InvalidOperation
from pathlib import Path


class Decision(typ.NamedTuple):
    """Describe whether the CLI should pass, publish and annotate a run."""

    passed: bool
    write: bool
    warn: bool


def read_baseline(file: Path) -> float:
    """Return the stored baseline coverage or 0.0 if missing/invalid."""
    if file.is_file():
        try:
            value = float(file.read_text().strip())
        except ValueError:
            return 0.0
        if math.isfinite(value) and not 0 <= value <= 100:
            message = f"baseline in {file} must be from 0 to 100, got {value}"
            raise ValueError(message)
        return value if math.isfinite(value) else 0.0
    return 0.0


def validate_floor(text: str) -> Decimal:
    """Parse a floor from its text: 0 to 100, at most two decimal places.

    The text is read as a decimal, never through a float, so a value that a
    float would round (``85.000000000000001``) is refused rather than altered.
    """
    message = (
        "ratchet floor must be a number from 0 to 100 with at most two "
        f"decimal places, got {text!r}"
    )
    try:
        floor = Decimal(text.strip())
    except InvalidOperation:
        raise ValueError(message) from None
    in_range = floor.is_finite() and 0 <= floor <= 100
    if not in_range or floor != floor.quantize(Decimal("0.01")):
        raise ValueError(message)
    return floor


def validate_current(current: float) -> float:
    """Return ``current`` if it is a finite number from 0 to 100, else refuse it."""
    if not 0 <= current <= 100:
        message = (
            f"current coverage must be a finite number from 0 to 100, got {current}"
        )
        raise ValueError(message)
    return current


def decide(
    current: float, baseline: float, floor: Decimal, *, strict: bool
) -> Decision:
    """Compare rounded percentages using strict or one-point tolerance mode."""
    measured = Decimal(repr(current))
    stored = Decimal(repr(baseline))
    delta = measured - stored
    if 0 < floor < stored:
        passed = measured >= floor
        return Decision(passed, passed, passed and delta < -1)
    if strict:
        return Decision(delta >= 0, delta >= 0, warn=False)
    return Decision(delta >= -1, delta > 1, warn=False)
