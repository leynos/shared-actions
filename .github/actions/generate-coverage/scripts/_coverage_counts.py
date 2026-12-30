"""Coverage count arithmetic and aggregate LLVM report selection."""

import json
from pathlib import Path


def format_percent(covered: int, total: int) -> str:
    """Round half up to hundredths without an intermediate floating point."""
    if not 0 <= covered <= total:
        message = "invalid line counts"
        raise ValueError(message)
    hundredths = (20000 * covered + total) // (2 * total) if total else 0
    whole, fraction = divmod(hundredths, 100)
    return f"{whole}.{fraction:02d}"


def read_llvm_summary(report: Path) -> str:
    """Read aggregate line counts from exactly one LLVM export dataset.

    Raises
    ------
    ValueError
        If the JSON is malformed or has missing, ambiguous or invalid counts.
    OSError
        If the export cannot be read.
    """
    match json.loads(report.read_text(encoding="utf-8")):
        case {
            "data": [
                {
                    "totals": {
                        "lines": {"covered": int() as hit, "count": int() as total}
                    }
                }
            ]
        } if not isinstance(hit, bool) and not isinstance(total, bool):
            return format_percent(hit, total)
        case _:
            message = "expected exactly one dataset with aggregate line counts"
            raise ValueError(message)
