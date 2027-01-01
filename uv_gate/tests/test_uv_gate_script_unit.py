"""Unit tests for the pure checks behind ``uv_gate script``."""

from __future__ import annotations

import pathlib

import pytest

import uv_gate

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
