"""The published examples of the `extra-cargo-args` migration guide."""

from __future__ import annotations

from pathlib import Path

import yaml

from ._doc_examples import load_tested_examples

DOC = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "migrating-to-generate-coverage-extra-cargo-args.md"
)


def test_the_migration_guide_examples_are_marked_and_loadable() -> None:
    """Every fence is marked and the shared loader reads the published text."""
    examples = load_tested_examples(DOC)

    assert set(examples) == {"exclude-crates", "single-crate"}


def test_the_exclusion_example_refines_the_workspace() -> None:
    """The exclusion example keeps the workspace selector it refines."""
    step = yaml.safe_load(load_tested_examples(DOC)["exclude-crates"])[0]

    assert step["uses"].startswith(
        "leynos/shared-actions/.github/actions/generate-coverage@"
    )
    assert step["with"]["extra-cargo-args"] == (
        "--exclude rustc-proxy --exclude lint-fixture"
    )


def test_the_package_example_selects_one_crate() -> None:
    """The package example narrows coverage to the named crate."""
    step = yaml.safe_load(load_tested_examples(DOC)["single-crate"])[0]

    assert step["with"]["extra-cargo-args"] == "--package coverage-helper"
