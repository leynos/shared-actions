"""Coverage parsing helpers."""

from __future__ import annotations

import logging
import re
import typing as typ
from decimal import ROUND_HALF_UP, Decimal

import typer

try:  # runtime import for graceful fallback
    from lxml import etree
except ImportError as exc:  # pragma: no cover - fail fast if dependency missing
    typer.echo(
        "lxml is required for Cobertura parsing. Install with 'pip install lxml'.",
        err=True,
    )
    raise typer.Exit(1) from exc

logger = logging.getLogger(__name__)

# Match coverage.py's CLI output which rounds half up to two decimal places.
# ROUND_HALF_UP ensures we report the same values as the tool's summary.
QUANT = Decimal("0.01")

if typ.TYPE_CHECKING:  # pragma: no cover - import for type hints only
    from pathlib import Path


def _count(value: str | None, field: str) -> int:
    """Require a non-negative integer attribute."""
    if value is None or not value.isascii() or not value.isdecimal():
        message = f"missing or invalid {field}"
        raise ValueError(message)
    return int(value)


def _line_counts(xml_file: Path) -> tuple[int, int]:
    """Prefer class line detail over the optional Cobertura summary."""
    root = etree.parse(str(xml_file)).getroot()
    if root.tag != "coverage":
        message = "expected a coverage root"
        raise ValueError(message)
    total = covered = 0
    for line in root.iterfind(".//class/lines/line"):
        total += 1
        covered += _count(line.get("hits"), "hits") > 0
    if total:
        return covered, total
    return (
        _count(root.get("lines-covered"), "lines-covered"),
        _count(root.get("lines-valid"), "lines-valid"),
    )


def _format_percent(covered: int, total: int) -> str:
    """Round half up to hundredths without an intermediate floating point."""
    if not 0 <= covered <= total:
        message = "invalid line counts"
        raise ValueError(message)
    hundredths = (20000 * covered + total) // (2 * total) if total else 0
    whole, fraction = divmod(hundredths, 100)
    return f"{whole}.{fraction:02d}"


def get_line_coverage_percent_from_cobertura(xml_file: Path) -> str:
    """Read overall line coverage from a Cobertura XML file.

    Parameters
    ----------
    xml_file : Path
        Report with class line hits or explicit summary counts.

    Returns
    -------
    str
        Percentage with two decimal places, including 0.00 for zero lines.

    Raises
    ------
    typer.Exit
        If the report is unreadable, malformed or contains impossible counts.
    """
    try:
        return _format_percent(*_line_counts(xml_file))
    except (OSError, etree.XMLSyntaxError, ValueError) as exc:
        typer.echo(f"Invalid Cobertura file {xml_file}: {exc}", err=True)
        raise typer.Exit(1) from exc


def get_line_coverage_percent_from_lcov(lcov_file: Path) -> str:
    """Return the overall line coverage percentage from an ``lcov.info`` file."""
    try:
        text = lcov_file.read_text(encoding="utf-8")
    except OSError as exc:
        typer.echo(f"Could not read {lcov_file}: {exc}", err=True)
        raise typer.Exit(1) from exc

    def total(tag: str) -> int:
        """Sum the integer values of every lcov record with the given tag.

        Matches lines of the form ``TAG:<digits>`` in the file text. If conversion
        raises ``ValueError``, the malformed data is reported and the process exits
        with status 1.
        """
        values = re.findall(rf"^{tag}:(\d+)$", text, flags=re.MULTILINE)
        try:
            return sum(int(v) for v in values)
        except ValueError as exc:
            typer.echo(f"Malformed lcov data in {lcov_file}: {exc}", err=True)
            raise typer.Exit(1) from exc

    lines_found = total("LF")
    lines_hit = total("LH")

    if lines_found == 0:
        logger.warning(
            "No lines found in lcov data. This may indicate an empty or "
            "misconfigured lcov file."
        )

    if lines_found == 0:
        return "0.00"

    percent = (Decimal(lines_hit) / Decimal(lines_found) * 100).quantize(
        QUANT, rounding=ROUND_HALF_UP
    )
    return f"{percent}"
