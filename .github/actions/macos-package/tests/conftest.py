"""Shared pytest fixtures for the macOS packaging action scripts."""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import sys
import typing as typ
from pathlib import Path

import pytest

if typ.TYPE_CHECKING:
    from collections import abc as cabc
else:  # pragma: no cover - runtime fallback for annotations
    cabc = typ.cast("object", None)

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def scripts_dir() -> Path:
    """Return the path to the macOS packaging action scripts."""
    return SCRIPTS_DIR


@pytest.fixture
def repo_root() -> Path:
    """Return the repository root."""
    return REPO_ROOT


@pytest.fixture
def load_module(monkeypatch: pytest.MonkeyPatch) -> cabc.Callable[[str], object]:
    """Return a loader that imports a script module with fresh state."""

    def _load(name: str) -> object:
        """Import the named script from the scripts directory as a new module."""
        module_name = f"macos_package_{name}"
        script_path = SCRIPTS_DIR / f"{name}.py"
        if not script_path.exists():
            msg = f"Unknown script: {name}"
            raise FileNotFoundError(msg)

        monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
        monkeypatch.syspath_prepend(str(REPO_ROOT))
        for candidate in (
            module_name,
            name,
            "_utils",
            "_filesystem_inspection",
            "_staging_guard",
            "_volume_semantics",
        ):
            monkeypatch.delitem(sys.modules, candidate, raising=False)

        spec = importlib.util.spec_from_file_location(module_name, script_path)
        if spec is None or spec.loader is None:
            msg = f"Failed to load module specification for {name}"
            raise RuntimeError(msg)
        module = importlib.util.module_from_spec(spec)
        # Dataclasses resolve string annotations through
        # ``sys.modules[cls.__module__]``; register the module so that lookup
        # succeeds on interpreters that require it.
        monkeypatch.setitem(sys.modules, module_name, module)
        spec.loader.exec_module(module)
        return module

    return _load


@pytest.fixture
def assert_permissions() -> cabc.Callable[[Path, int], None]:
    """Return a helper that validates staged file permissions."""

    def _assert_permissions(path: Path, expected: int) -> None:
        """Fail unless ``path`` has the expected mode, or access on Windows."""
        mode = path.stat().st_mode & 0o777
        if sys.platform == "win32":
            # Windows only tracks the read-only attribute, so best-effort verify
            # that staged files remain readable and, when expected, writable.
            if not os.access(path, os.R_OK):
                pytest.fail(f"{path} should be readable")
            if (expected & 0o200) and not os.access(path, os.W_OK):
                pytest.fail(f"{path} should be writable")
            return
        if mode != expected:
            pytest.fail(
                f"Expected mode {oct(expected)}, got {oct(mode)} for {path}",
            )

    return _assert_permissions


@pytest.fixture
def write_file() -> cabc.Callable[..., Path]:
    """Return a helper that writes a file with an optional mode."""

    def _write_file(path: Path, content: str, *, mode: int | None = None) -> Path:
        """Write ``content`` to ``path`` and optionally set its mode."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        if mode is not None:
            path.chmod(mode)
        return path

    return _write_file


@pytest.fixture(scope="module")
def volume_module() -> object:
    """Load the volume-semantics module once for property-based tests."""
    script = SCRIPTS_DIR / "_volume_semantics.py"
    spec = importlib.util.spec_from_file_location("property_volume_semantics", script)
    if spec is None or spec.loader is None:
        msg = "Failed to load _volume_semantics for property tests"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(SCRIPTS_DIR))
        patch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
    return module


@dataclasses.dataclass
class _PayloadEnv:
    """Common state for the additional-files tests."""

    module: object
    load_module: cabc.Callable[[str], object]
    tmp_path: Path
    write_file: cabc.Callable[..., Path]
    monkeypatch: pytest.MonkeyPatch


@pytest.fixture
def payload_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_module: cabc.Callable[[str], object],
    write_file: cabc.Callable[..., Path],
) -> _PayloadEnv:
    """Load prepare_payload in a temporary workspace.

    Returns
    -------
    _PayloadEnv
        The loaded module together with the temporary workspace, file helper,
        module loader and monkeypatch instance shared by the payload tests.
    """
    monkeypatch.chdir(tmp_path)
    return _PayloadEnv(
        module=load_module("prepare_payload"),
        load_module=load_module,
        tmp_path=tmp_path,
        write_file=write_file,
        monkeypatch=monkeypatch,
    )


@pytest.fixture(autouse=True)
def _reset_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure Cyclopts parsers do not inherit pytest's CLI arguments."""
    monkeypatch.setattr(sys, "argv", ["uv"])


@pytest.fixture
def gh_output_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """Set ``GITHUB_ENV``/``GITHUB_OUTPUT`` to files within ``tmp_path``."""
    env_file = tmp_path / "github.env"
    output_file = tmp_path / "github.out"
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    return env_file, output_file
