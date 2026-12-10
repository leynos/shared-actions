"""Load the action's standalone scripts under a fresh module identity.

The scripts are executed as ``uv`` script entry points rather than as an
installed package, so tests load them from source with fresh module state for
each test. This module is the action's test-facing name for the shared loader
in ``_coverage_test_support``; keeping one implementation means cache eviction,
module registration and import-error handling change in one place.
"""

from __future__ import annotations

import typing as typ

from _coverage_test_support import _load_module

if typ.TYPE_CHECKING:  # pragma: no cover - type hints only
    from types import ModuleType

    import pytest


def load_script_module(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> ModuleType:
    """Import ``name`` from the ``scripts`` directory with real dependencies.

    ``_load_module`` pushes the script and repository directories onto
    ``sys.path`` through ``monkeypatch``, evicts ``name`` and
    ``coverage_parsers`` from ``sys.modules``, and registers the module while it
    executes so dataclasses can resolve postponed annotations. Because
    ``monkeypatch`` owns those edits, they are reverted when the requesting
    test ends, and each call still yields a freshly executed module whose state
    can be mutated without affecting other tests.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Fixture used to scope the ``sys.path`` and ``sys.modules`` changes to
        the calling test.
    name : str
        Module name to import, matching a ``<name>.py`` file in the action's
        ``scripts`` directory (for example ``"run_rust"`` or ``"run_python"``).

    Returns
    -------
    ModuleType
        The freshly executed module.

    Raises
    ------
    RuntimeError
        If no import spec or loader can be built for ``name``, which usually
        means the script file is missing from the ``scripts`` directory.

    Examples
    --------
    Expose a script as a fixture so every test gets untouched module state::

        @pytest.fixture
        def run_rust_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
            return load_script_module(monkeypatch, "run_rust")
    """
    return _load_module(monkeypatch, name)
