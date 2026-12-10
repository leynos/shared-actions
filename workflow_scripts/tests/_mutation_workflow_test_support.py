"""Shared parsing helpers for the mutation-workflow shape contracts.

The contracts are split across sibling test modules by responsibility:
workflow-source relocation, the Setup Rust pin, and the caller checkout
inputs. This module holds only the shared workflow parser and step helpers,
so a parsing change lands in one place.
"""

from __future__ import annotations

import importlib.util
import typing as typ
from pathlib import Path

WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"
WORKFLOW_NAMES = ("mutation-cargo.yml", "mutation-mutmut.yml")

CHECKOUT_STEP = "Checkout workflow repository"
RELOCATE_STEP = "Relocate workflow source"

#: Where the workflow repository is checked out inside the caller's workspace.
CHECKOUT_PATH = "./workflow-src"
RELOCATED_DIR_EXPR = "${{ steps.relocate-workflow-source.outputs.workflow_dir }}"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_shared_loader() -> typ.Callable[[Path], object]:
    """Load the duplicate-key workflow parser by path.

    Importing ``tests.workflows`` by package name depends on how pytest has
    arranged ``sys.path`` and on no other ``tests`` package shadowing it. A
    path load keeps the contract identical on every runner.
    """
    path = REPO_ROOT / "tests" / "workflows" / "workflow_yaml.py"
    spec = importlib.util.spec_from_file_location("_shared_workflow_yaml", path)
    if spec is None or spec.loader is None:  # pragma: no cover - path is fixed
        message = f"cannot load the shared workflow parser from {path}"
        raise RuntimeError(message)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return typ.cast("typ.Callable[[Path], object]", module.load_workflow)


load_workflow = _load_shared_loader()


def _load(workflow_name: str) -> dict[str, object]:
    """Parse a workflow with the shared duplicate-key-checking loader."""
    document = load_workflow(WORKFLOWS_DIR / workflow_name)
    assert isinstance(document, dict), f"{workflow_name} must parse as a mapping"
    return typ.cast("dict[str, object]", document)


def jobs(workflow_name: str) -> dict[str, dict[str, object]]:
    """Parse a workflow file and return its jobs mapping."""
    job_map = _load(workflow_name).get("jobs")
    assert isinstance(job_map, dict), f"{workflow_name} must declare a jobs mapping"
    return typ.cast("dict[str, dict[str, object]]", job_map)


def steps(job: dict[str, object]) -> list[dict[str, object]]:
    """Return a job's step list."""
    step_list = job.get("steps")
    assert isinstance(step_list, list), "job must declare a steps list"
    return typ.cast("list[dict[str, object]]", step_list)


def step_names(steps: list[dict[str, object]]) -> list[object]:
    """Return the step names in order."""
    return [step.get("name") for step in steps]


def condition(step: dict[str, object]) -> str:
    """Return a step's condition without its expression wrapper or extra spaces."""
    text = " ".join(str(step.get("if", "")).split())
    inner = text
    if text.startswith("${{"):
        inner = inner.removeprefix("${{")
    if inner.endswith("}}"):
        inner = inner.removesuffix("}}")
    return inner.strip()


def workflow(workflow_name: str) -> dict[str, object]:
    """Parse a workflow file and return its document."""
    return _load(workflow_name)
