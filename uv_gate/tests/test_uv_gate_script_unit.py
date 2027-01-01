"""Unit tests for the pure checks behind ``uv_gate script``."""

from __future__ import annotations

import pathlib
import typing as typ

import pytest

import uv_gate

if typ.TYPE_CHECKING:
    from pathlib import Path

SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(
    "requirement",
    [
        "name==1.0",
        "name == 1.0",
        "name (==1.0)",
        "name[extra]==1.0",
        "name==1.0; python_version < '3.11'",
        f"name @ git+https://example.invalid/t.git@{SHA} ; sys_platform == 'linux'",
    ],
)
def test_exact_requirements_are_pins(requirement: str) -> None:
    """Markers, spacing and parentheses do not change what is pinned."""
    assert uv_gate._is_pinned_requirement(requirement), requirement


@pytest.mark.parametrize(
    "requirement",
    [
        "name",
        "name>=1.0",
        "name (>=1.0)",
        "name==1.*",
        "name==1.0,<2",
        "name @ git+https://example.invalid/t.git@main",
        1,
    ],
)
def test_open_requirements_are_not_pins(requirement: object) -> None:
    """Anything that can resolve to a second version is refused."""
    assert not uv_gate._is_pinned_requirement(requirement), requirement


def test_the_script_block_is_returned_without_its_comment_marks() -> None:
    """A blank comment line stays a blank line."""
    text = "# /// script\n# a = 1\n#\n# b = 2\n# ///\n"
    assert uv_gate._script_block(pathlib.Path("s.py"), text) == "a = 1\n\nb = 2\n"


def test_a_block_of_another_type_is_not_the_script_block() -> None:
    """Only a ``script`` block counts."""
    with pytest.raises(uv_gate.GateError, match="exactly one PEP 723"):
        uv_gate._script_block(pathlib.Path("s.py"), "# /// tool\n# a = 1\n# ///\n")


@pytest.mark.parametrize(
    ("metadata", "settings"),
    [
        ({}, {}),
        ({"tool": {}}, {}),
        ({"tool": {"uv": {"exclude-newer": "x"}}}, {"exclude-newer": "x"}),
        ({"tool": 3}, 3),
    ],
)
def test_the_uv_settings_are_found(
    metadata: dict[str, object], settings: object
) -> None:
    """A malformed ``tool`` value is returned, so that it is refused."""
    assert uv_gate._uv_settings(metadata) == settings


@pytest.mark.parametrize(
    "options", [[], ["--python", "3.13"], ["-p", "3.13"], ["--python=3.13"]]
)
def test_the_interpreter_may_be_chosen(options: list[str]) -> None:
    """No other option is needed before ``--``."""
    uv_gate._refuse_script_options(options)


@pytest.mark.parametrize(
    "options", [["--python"], ["--with", "x"], ["--locked"], ["-p"]]
)
def test_other_options_are_refused(options: list[str]) -> None:
    """An option that could change the environment never reaches uv."""
    with pytest.raises(uv_gate.GateError):
        uv_gate._refuse_script_options(options)


def test_a_lock_beside_the_script_is_all_that_is_asked(tmp_path: Path) -> None:
    """A locked script's inline block is not checked."""
    script = tmp_path / "s.py"
    script.write_text('# /// script\n# dependencies = ["x>=1"]\n# ///\n')
    (tmp_path / "s.py.lock").write_text("version = 1\n")
    assert uv_gate.script_is_locked(script)


def test_an_unlocked_pinned_script_is_accepted(tmp_path: Path) -> None:
    """It is reported as unlocked, so nothing is frozen."""
    script = tmp_path / "s.py"
    script.write_text('# /// script\n# dependencies = ["x==1"]\n# ///\n')
    assert not uv_gate.script_is_locked(script)


def test_a_release_date_cut_off_is_allowed() -> None:
    """``exclude-newer`` cannot replace a pin."""
    metadata = {"dependencies": ["x==1"], "tool": {"uv": {"exclude-newer": "t"}}}
    uv_gate._refuse_unpinned(pathlib.Path("s.py"), metadata)


@pytest.mark.parametrize(
    "metadata",
    [
        {"tool": 3},
        {"tool": {"uv": 3}},
        {"tool": {"uv": {"constraint-dependencies": []}}},
        {"dependencies": "x==1"},
        {"dependencies": ["x>=1"]},
    ],
)
def test_metadata_that_does_not_fix_every_pin_is_refused(
    metadata: dict[str, object],
) -> None:
    """Malformed settings are refused like open ones."""
    with pytest.raises(uv_gate.GateError):
        uv_gate._refuse_unpinned(pathlib.Path("s.py"), metadata)


def test_a_pinned_tool_request_is_accepted() -> None:
    """A requirements file by name is fine."""
    uv_gate._validate_tool(["--from", "x==1", "--with-requirements", "r.txt"], ["x"])


@pytest.mark.parametrize(
    "before",
    [["--from", "x"], ["--from", "x==1", "--with-requirements=-"]],
)
def test_a_tool_request_is_refused(before: list[str]) -> None:
    """Unpinned, or reading standard input."""
    with pytest.raises(uv_gate.GateError):
        uv_gate._validate_tool(before, ["x"])
