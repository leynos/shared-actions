"""Check independent package-environment precedence without ambient inputs.

The fixed example and generated cases capture caller-selected Plumbum/process
controls before applying frozen inputs through the package child composition
helper. They verify precedence, input preservation and independent outputs.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from test_support.packaging_environment import (
    PackagingEnvironment,
    _package_child_environment,
)


def test_frozen_inputs_override_divergent_process_and_plumbum_mappings() -> None:
    """Frozen inputs win and process controls override stale Plumbum snapshots."""
    plumbum = {
        "INPUT_BINARY_DIR": "plumbum-output",
        "INPUT_PACKAGE_NAME": "plumbum-package",
        "PATH": "plumbum-path",
        "LOCAL_ONLY": "retained",
    }
    process = {
        "INPUT_BINARY_DIR": "process-output",
        "INPUT_PACKAGE_NAME": "process-package",
        "PATH": "process-path",
        "PROCESS_ONLY": "retained",
    }
    frozen = {
        "INPUT_BINARY_DIR": "frozen-output",
        "INPUT_PACKAGE_NAME": "frozen-package",
    }
    originals = (plumbum.copy(), process.copy(), frozen.copy())

    captured = PackagingEnvironment({**plumbum, **process}, lambda _name: None)
    child = _package_child_environment(captured.process_environment, frozen)
    assert child is not captured.process_environment, (
        "The child must be independent of its captured controls"
    )

    assert child == {
        **frozen,
        "PATH": "process-path",
        "LOCAL_ONLY": "retained",
        "PROCESS_ONLY": "retained",
    }, "Frozen inputs must win while fresh process controls retain priority"
    assert (plumbum, process, frozen) == originals, (
        "Environment composition must leave every supplied mapping unchanged"
    )
    assert all(child is not original for original in (plumbum, process, frozen)), (
        "The child environment must be an independent mapping"
    )


@given(
    plumbum_entries=st.dictionaries(
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
        st.text(max_size=12),
        max_size=10,
    ),
    process_entries=st.dictionaries(
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
        st.text(max_size=12),
        max_size=10,
    ),
    frozen_entries=st.dictionaries(
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
        st.text(max_size=12),
        max_size=10,
    ),
)
@settings(max_examples=50)
def test_generated_environment_merge_preserves_precedence_and_inputs(
    plumbum_entries: dict[str, str],
    process_entries: dict[str, str],
    frozen_entries: dict[str, str],
) -> None:
    """Generated mappings preserve precedence and remain independently usable.

    Parameters
    ----------
    plumbum_entries : dict[str, str]
        Generated values from the captured Plumbum environment.
    process_entries : dict[str, str]
        Generated values from the fresh process environment.
    frozen_entries : dict[str, str]
        Generated values frozen for the package invocation.
    """
    plumbum = {
        **plumbum_entries,
        "__all_sources__": "plumbum",
        "__process_precedence__": "plumbum",
        "__local_only__": "retained",
    }
    process = {
        **process_entries,
        "__all_sources__": "process",
        "__process_precedence__": "process",
        "__process_only__": "retained",
    }
    frozen = {
        **frozen_entries,
        "__all_sources__": "frozen",
        "__frozen_only__": "retained",
    }
    originals = (plumbum.copy(), process.copy(), frozen.copy())

    captured = PackagingEnvironment({**plumbum, **process}, lambda _name: None)
    child = _package_child_environment(captured.process_environment, frozen)
    assert child is not captured.process_environment, (
        "The child must be independent of its captured controls"
    )

    assert child == {**plumbum, **process, **frozen}, (
        "Generated overlapping keys must follow frozen, process, then Plumbum priority"
    )
    assert child["__all_sources__"] == "frozen", (
        "Frozen package values must override both environment mappings"
    )
    assert child["__process_precedence__"] == "process", (
        "Fresh process values must override captured Plumbum values"
    )
    assert all(
        child[key] == "retained"
        for key in ("__local_only__", "__process_only__", "__frozen_only__")
    ), "Unique keys from all three mappings must be retained"
    assert (plumbum, process, frozen) == originals, (
        "Merging must leave every supplied mapping unchanged"
    )
    assert all(child is not original for original in (plumbum, process, frozen)), (
        "The child mapping must not alias any supplied mapping"
    )

    child["__all_sources__"] = "child-only"

    assert (plumbum, process, frozen) == originals, (
        "Mutating the child mapping must not alter any supplied mapping"
    )


def test_process_controls_are_snapshotted_before_caller_mutation() -> None:
    """Later PATH changes must not redirect tools for an existing request."""
    controls = {"PATH": "captured"}
    environment = PackagingEnvironment(controls, lambda _name: None)
    controls["PATH"] = "changed"
    assert environment.process_environment["PATH"] == "captured", (
        "Package execution must retain the original process controls"
    )
