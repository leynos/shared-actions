"""Record immutable workflow and caller inputs alongside the shard report."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
from pathlib import Path

if __package__:
    from .mutation_capture import _write_metadata
    from .mutation_cargo_inventory import resolve_output_dir
else:
    from mutation_capture import _write_metadata
    from mutation_cargo_inventory import resolve_output_dir


def provenance() -> dict[str, object]:
    """Describe the workflow run without retaining caller-supplied commands.

    Returns
    -------
    dict[str, object]
        Versioned provenance shared by workers and the independent reporter.

    Raises
    ------
    KeyError
        A required workflow identity is absent from the environment.
    """
    settings = json.loads(os.environ["MUTATION_SETTINGS"])
    encoded = json.dumps(settings, sort_keys=True).encode()
    return {
        "schema_version": 1,
        "source_sha": os.environ["GITHUB_SHA"],
        "workflow_sha": os.environ["MUTATION_WORKFLOW_REF"],
        "configuration_digest": hashlib.sha256(encoded).hexdigest(),
        "run_id": os.environ["GITHUB_RUN_ID"],
    }


def _stage_report(target: str, arguments: str) -> Path:
    """Stage custom-output JSON alongside the standard per-shard upload."""
    directory = Path(target) / "mutants.out"
    source = Path(resolve_output_dir(target, shlex.split(arguments))) / "mutants.out"
    directory.mkdir(exist_ok=True)
    if source.resolve() != directory.resolve():
        for name in ("mutants.json", "outcomes.json"):
            file = source / name
            if (directory / name).exists():
                msg = f"ambiguous custom output and existing {directory / name}"
                raise ValueError(msg)
            if file.is_file():
                shutil.copyfile(file, directory / name)
    return directory


if __name__ == "__main__":
    settings = json.loads(os.environ["MUTATION_SETTINGS"])
    directory = _stage_report(os.environ["MUTATION_DIRECTORY"], settings["extra-args"])
    _write_metadata(
        directory / "execution.json",
        {
            **provenance(),
            "target": json.loads(os.environ["MUTATION_TARGET"]),
            "outcome": os.environ["MUTATION_OUTCOME"],
        },
    )
