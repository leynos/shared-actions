"""Check independent package-environment precedence without ambient inputs."""

from __future__ import annotations

from test_support.packaging_environment import _package_child_environment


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

    child = _package_child_environment(plumbum, process, frozen)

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
