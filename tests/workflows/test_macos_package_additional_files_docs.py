"""Contract for the macos-package additional-files migration guide."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

from ._doc_examples import load_tested_examples

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
GUIDE = REPOSITORY_ROOT / "docs" / "migrating-to-macos-package-additional-files.md"
SCRIPTS = REPOSITORY_ROOT / ".github" / "actions" / "macos-package" / "scripts"

_BEFORE = "macos-package-additional-files-before"
_AFTER = "macos-package-additional-files-after"


def _step(example: str) -> dict[str, object]:
    """Return the first step of a single-step YAML example."""
    steps = yaml.safe_load(example)
    return steps[0]


def _load_prepare_payload() -> object:
    """Load the payload script with its sibling modules importable."""
    spec = importlib.util.spec_from_file_location(
        "docs_prepare_payload", SCRIPTS / "prepare_payload.py"
    )
    if spec is None or spec.loader is None:
        msg = "Failed to load prepare_payload for the docs contract"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(SCRIPTS))
        patch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
    return module


def test_the_guide_marks_its_before_and_after_examples() -> None:
    """Both examples load, and only the after example adds the input."""
    examples = load_tested_examples(GUIDE)

    before = _step(examples[_BEFORE])["with"]
    after = _step(examples[_AFTER])["with"]
    assert "additional-files" not in before
    assert "additional-files" in after


def test_the_after_example_mappings_resolve_beneath_the_prefix(
    tmp_path: Path,
) -> None:
    """Exercise the documented mappings through the action's resolver."""
    examples = load_tested_examples(GUIDE)
    after = _step(examples[_AFTER])["with"]
    mappings = after["additional-files"]
    module = _load_prepare_payload()
    prefix = tmp_path / "pkgroot"
    prefix.mkdir()

    specs = module._split_additional_specs(mappings)
    assert len(specs) == 3
    for source_text, destination_text in specs:
        source = tmp_path / source_text
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("completion", encoding="utf-8")
        resolved_source = module.ensure_regular_file(source, "Additional file source")
        destination = module._resolve_additional_destination(
            destination_text,
            resolved_source.name,
            prefix,
            module.VolumeInspector(),
        )
        assert prefix.resolve() in destination.parents
