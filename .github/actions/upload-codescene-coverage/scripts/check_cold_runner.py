"""Check the offline prerequisites of the CodeScene parser proof."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from xml.etree import ElementTree

from prove_parser import FIXTURE_GLOB


def _check_fixtures() -> None:
    """Require at least one report and parse every matching XML file."""
    reports = sorted(Path.cwd().glob(FIXTURE_GLOB))
    if not reports:
        sys.exit("no Slipcover cobertura fixtures remain for the parser proof")
    for report in reports:
        try:
            ElementTree.parse(report)  # noqa: S314 - repository fixtures
        except ElementTree.ParseError as error:
            sys.exit(f"{report.name}: {error}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("cli", "fixtures"))
    if parser.parse_args().check == "fixtures":
        _check_fixtures()
    elif shutil.which("cs-coverage"):
        sys.exit("cs-coverage was unexpectedly preinstalled on this runner")
