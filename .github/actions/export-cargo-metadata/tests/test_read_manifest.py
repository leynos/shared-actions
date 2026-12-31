"""Tests for the ``export-cargo-metadata`` read_manifest script."""

from __future__ import annotations

import importlib.util
import sys
import typing as typ
from pathlib import Path
from types import ModuleType

import pytest
from syspath_hack import prepend_project_root, prepend_to_syspath

MODULE_PATH = Path(__file__).resolve().parent.parent / "scripts" / "read_manifest.py"
SCRIPT_DIR = MODULE_PATH.parent
prepend_to_syspath(SCRIPT_DIR)

# Add repository root for cargo_utils and bool_utils imports
prepend_project_root(start=SCRIPT_DIR)

spec = importlib.util.spec_from_file_location("read_manifest_module", MODULE_PATH)
if spec is None or spec.loader is None:  # pragma: no cover - defensive import guard
    message = "Unable to load read_manifest module for testing"
    raise RuntimeError(message)
module = importlib.util.module_from_spec(spec)
if not isinstance(module, ModuleType):  # pragma: no cover - importlib contract
    message = "module_from_spec did not return a ModuleType"
    raise TypeError(message)
sys.modules[spec.name] = module
spec.loader.exec_module(module)  # type: ignore[misc]
read_manifest_mod = module

if typ.TYPE_CHECKING:
    from pathlib import Path as PathType


def _write_manifest(path: PathType, content: str) -> None:
    """Write a manifest with content to path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _load_and_extract(
    tmp_path: PathType, manifest_content: str, field: str
) -> str | None:
    """Write a manifest, load it, and extract a field."""
    from cargo_utils import read_manifest

    manifest_path = tmp_path / "Cargo.toml"
    _write_manifest(manifest_path, manifest_content)
    manifest = read_manifest(manifest_path)
    return read_manifest_mod._extract_field(manifest, manifest_path, field)


def test_prepend_project_root_works_outside_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: PathType
) -> None:
    """prepend_project_root(start=...) resolves repo root outside current cwd."""
    repo_root = Path(__file__).resolve().parents[4]
    original_modules = {
        name: sys.modules.get(name) for name in ("cargo_utils", "bool_utils")
    }
    for name in original_modules:
        sys.modules.pop(name, None)

    trimmed_path = [entry for entry in sys.path if Path(entry).resolve() != repo_root]
    monkeypatch.setattr(sys, "path", trimmed_path)
    monkeypatch.chdir(tmp_path)

    prepend_project_root(start=SCRIPT_DIR)

    import importlib

    cargo_utils = importlib.import_module("cargo_utils")
    bool_utils = importlib.import_module("bool_utils")

    assert Path(cargo_utils.__file__).resolve().is_relative_to(repo_root)
    assert Path(bool_utils.__file__).resolve().is_relative_to(repo_root)
    assert any(Path(entry).resolve() == repo_root for entry in sys.path)

    for name, mod in original_modules.items():
        if mod is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = mod


@pytest.mark.parametrize(
    ("manifest_content", "field", "expected"),
    [
        pytest.param(
            '[package]\nname = "test-pkg"\nversion = "1.0.0"\n',
            "name",
            "test-pkg",
            id="name_field",
        ),
        pytest.param(
            '[package]\nname = "test-pkg"\nversion = "2.3.4"\n',
            "version",
            "2.3.4",
            id="version_field",
        ),
        pytest.param(
            '[package]\nname = "my-lib"\nversion = "1.0.0"\n\n'
            '[[bin]]\nname = "my-cli"\npath = "src/main.rs"\n',
            "bin-name",
            "my-cli",
            id="bin_name_from_bin_section",
        ),
        pytest.param(
            '[package]\nname = "fallback-pkg"\nversion = "1.0.0"\n',
            "bin-name",
            "fallback-pkg",
            id="bin_name_from_package",
        ),
        pytest.param(
            '[package]\nname = "test-pkg"\nversion = "1.0.0"\n'
            'description = "A test package"\n',
            "description",
            "A test package",
            id="description_present",
        ),
        pytest.param(
            '[package]\nname = "test-pkg"\nversion = "1.0.0"\n'
            'description = "  whitespace padded  "\n',
            "description",
            "whitespace padded",
            id="description_whitespace_trimmed",
        ),
        pytest.param(
            '[package]\nname = "test-pkg"\nversion = "1.0.0"\n',
            "description",
            None,
            id="description_missing",
        ),
        pytest.param(
            '[package]\nname = "test-pkg"\nversion = "1.0.0"\n',
            "unknown-field",
            None,
            id="unknown_field",
        ),
    ],
)
def test_extract_field(
    tmp_path: PathType, manifest_content: str, field: str, expected: str | None
) -> None:
    """Verify _extract_field handles various manifest formats and field types."""
    result = _load_and_extract(tmp_path, manifest_content, field)
    assert result == expected


def _setup_github_env(
    monkeypatch: pytest.MonkeyPatch, workspace: PathType
) -> tuple[PathType, PathType]:
    """Set up GITHUB_* environment variables and return output/env file paths."""
    output_file = workspace / "outputs"
    env_file = workspace / "env"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(workspace))
    return output_file, env_file


def test_main_exports_outputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: PathType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The main function should write outputs to GITHUB_OUTPUT."""
    _write_manifest(
        tmp_path / "Cargo.toml",
        '[package]\nname = "demo-pkg"\nversion = "3.4.5"\n',
    )
    output_file, _ = _setup_github_env(monkeypatch, tmp_path)

    read_manifest_mod.main(
        manifest_path="Cargo.toml",
        fields="name,version",
        export_to_env="false",
    )

    contents = output_file.read_text(encoding="utf-8").splitlines()
    assert "name=demo-pkg" in contents
    assert "version=3.4.5" in contents

    captured = capsys.readouterr()
    assert "Exported:" in captured.out


def test_main_exports_to_env_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: PathType,
) -> None:
    """The main function should write to GITHUB_ENV when enabled."""
    _write_manifest(
        tmp_path / "Cargo.toml",
        '[package]\nname = "env-pkg"\nversion = "1.2.3"\n',
    )
    _, env_file = _setup_github_env(monkeypatch, tmp_path)

    read_manifest_mod.main(
        manifest_path="Cargo.toml",
        fields="name,version",
        export_to_env="true",
    )

    env_contents = env_file.read_text(encoding="utf-8").splitlines()
    assert "NAME=env-pkg" in env_contents
    assert "VERSION=1.2.3" in env_contents


def test_main_handles_missing_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: PathType,
) -> None:
    """The main function should fail gracefully for missing manifests."""
    _setup_github_env(monkeypatch, tmp_path)

    recorded_errors: list[tuple[str, str]] = []

    def record_error(
        title: str,
        message: str,
        *,
        path: PathType | None = None,
    ) -> None:
        """Record the title and message, discarding the path."""
        del path  # unused, required by signature
        recorded_errors.append((title, message))

    monkeypatch.setattr(read_manifest_mod, "_emit_error", record_error)

    with pytest.raises(SystemExit) as excinfo:
        read_manifest_mod.main(
            manifest_path="Cargo.toml",
            fields="name,version",
            export_to_env="false",
        )

    assert excinfo.value.code == 1
    assert recorded_errors
    first_title, _ = recorded_errors[0]
    assert "read failure" in first_title


def test_main_handles_invalid_export_to_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: PathType,
) -> None:
    """The main function should reject invalid export-to-env values."""
    workspace = tmp_path
    manifest_path = workspace / "Cargo.toml"
    _write_manifest(
        manifest_path,
        '[package]\nname = "test"\nversion = "1.0.0"\n',
    )

    output_file = workspace / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(workspace))

    recorded_errors: list[tuple[str, str]] = []

    def record_error(
        title: str,
        message: str,
        *,
        path: PathType | None = None,
    ) -> None:
        """Record the title and message, discarding the path."""
        del path  # unused, required by signature
        recorded_errors.append((title, message))

    monkeypatch.setattr(read_manifest_mod, "_emit_error", record_error)

    with pytest.raises(SystemExit) as excinfo:
        read_manifest_mod.main(
            manifest_path="Cargo.toml",
            fields="name,version",
            export_to_env="invalid-bool",
        )

    assert excinfo.value.code == 1
    assert recorded_errors
    first_title, first_message = recorded_errors[0]
    assert first_title == "Invalid input"
    assert "invalid-bool" in first_message


def test_main_warns_for_unknown_field(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: PathType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unknown fields emit a warning and are skipped."""
    _write_manifest(
        tmp_path / "Cargo.toml",
        '[package]\nname = "test-pkg"\nversion = "1.0.0"\n',
    )
    output_file, _ = _setup_github_env(monkeypatch, tmp_path)

    read_manifest_mod.main(
        manifest_path="Cargo.toml",
        fields="name,unknown-field",
        export_to_env="false",
    )

    captured = capsys.readouterr()
    assert "::warning::" in captured.out
    assert "unknown-field" in captured.out
    assert "Supported:" in captured.out

    # Verify known field was still exported
    contents = output_file.read_text(encoding="utf-8")
    assert "name=test-pkg" in contents


@pytest.mark.parametrize("export", ["true", "false"])
def test_multiline_records(
    tmp_path: PathType, monkeypatch: pytest.MonkeyPatch, export: str
) -> None:
    """Round-trip marker collisions, literal equals and adjacent records."""
    from composite_fragments import parse_outputs

    manifest = tmp_path / "Cargo.toml"
    description = "first=one\nEOF\nEOF_\nlast"
    _write_manifest(
        manifest, f'[package]\nname="demo"\ndescription="""{description}"""'
    )
    for key in ("GITHUB_OUTPUT", "GITHUB_ENV"):
        monkeypatch.setenv(key, str(tmp_path / key))
        (tmp_path / key).write_text("prior=kept\n", encoding="utf-8")

    read_manifest_mod.main(
        manifest_path=str(manifest), fields="description,name", export_to_env=export
    )
    output = (tmp_path / "GITHUB_OUTPUT").read_text(encoding="utf-8")
    assert parse_outputs(output.splitlines()) == {
        "prior": "kept",
        "description": description,
        "name": "demo",
    }
    env = (tmp_path / "GITHUB_ENV").read_text(encoding="utf-8")
    expected = {"prior": "kept"}
    if export == "true":
        expected.update(DESCRIPTION=description, NAME="demo")
    assert parse_outputs(env.splitlines()) == expected


def test_late_error_leaves_runner_files_untouched(
    tmp_path: PathType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validate all requested fields before appending the first record."""
    manifest = tmp_path / "Cargo.toml"
    _write_manifest(manifest, '[package]\nname="demo"\nversion=123')
    files = [tmp_path / key for key in ("GITHUB_ENV", "GITHUB_OUTPUT")]
    for path in files:
        monkeypatch.setenv(path.name, str(path))
        path.write_text("prior=kept\n", encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        read_manifest_mod.main(manifest_path=str(manifest), fields="name,version")
    assert error.value.code == 1
    for path in files:
        assert path.read_text(encoding="utf-8") == "prior=kept\n"


def test_annotation_components(capsys: pytest.CaptureFixture[str]) -> None:
    """Escape properties independently from the message and command syntax."""
    path = Path(r"C:\source,a%0A")
    read_manifest_mod._emit_error("field,a:b", "a,b:c%0A\r\nnext", path=path)
    assert capsys.readouterr().out == (
        r"::error file=C%3A\source%2Ca%250A,line=1,title=field%2Ca%3Ab"
        "::a,b:c%250A%0D%0Anext\n"
    )
