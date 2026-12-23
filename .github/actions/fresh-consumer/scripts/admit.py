#!/usr/bin/env python3
"""Refuse to publish archives that the fresh-consumer report does not cover."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import fc_admission
from fc_check import Runtime
from fc_model import FreshConsumerError


def main() -> int:
    """Compare the report with the archives about to be published.

    Reads ``INPUT_REPORT_PATH`` and ``INPUT_CANDIDATE_DIRECTORY``, and prints
    an annotation for each problem.

    Returns
    -------
    int
        0 when the report admits the archives, else 1.
    """
    try:
        report = json.loads(
            Path(os.environ["INPUT_REPORT_PATH"]).read_text(encoding="utf-8")
        )
        directory = Path(os.environ["INPUT_CANDIDATE_DIRECTORY"]).resolve()
        with tempfile.TemporaryDirectory(
            prefix="fresh-consumer-", ignore_cleanup_errors=True
        ) as work:
            runtime = Runtime(Path(work))
            runtime.prepare_cargo_home()
            problems = fc_admission.admit(
                report,
                directory,
                runtime.cargo(runtime.install(runtime.packaging)),
                runtime.work,
            )
    except (FreshConsumerError, OSError, KeyError, TypeError, ValueError) as error:
        problems = [f"the evidence cannot be read: {error}"]
    for problem in problems:
        print(f"::error title=fresh-consumer-admit::{problem}".replace("\n", "%0A"))
    if not problems:
        print("The report covers these exact archives.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
