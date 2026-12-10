"""Invalid mutmut scope configurations shared by the runner tests."""

from __future__ import annotations

import configparser
import dataclasses
import tomllib

import pytest


@dataclasses.dataclass(frozen=True, slots=True)
class InvalidMutmutScopeCase:
    """Inputs and expected error for one invalid scope configuration."""

    config_name: str | None
    contents: str | None
    expected_type: type[Exception]
    expected_message: str


INVALID_MUTMUT_SCOPE_CASES = [
    pytest.param(
        InvalidMutmutScopeCase(
            None,
            None,
            ValueError,
            "mutmut configuration must define source_paths",
        ),
        id="missing-configuration",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool.mutmut]\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="missing-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool.mutmut]\nsource_paths = []\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="empty-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut\nsource_paths = ["src/"]\n',
            tomllib.TOMLDecodeError,
            "Expected ']'",
        ),
        id="malformed-pyproject-toml",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "tool = 1\n",
            TypeError,
            "pyproject.toml [tool] must be a table",
        ),
        id="non-table-tool-setting",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool]\nmutmut = 1\n",
            TypeError,
            "pyproject.toml [tool.mutmut] must be a table",
        ),
        id="non-table-mutmut-setting",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            "[tool.mutmut]\nsource_paths = 1\n",
            TypeError,
            "mutmut source_paths must be a string or an array of strings",
        ),
        id="scalar-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/", 1]\n',
            TypeError,
            "mutmut source_paths must contain only strings",
        ),
        id="non-string-source-path",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\nonly_mutate = true\n',
            TypeError,
            "mutmut only_mutate must be a string or an array of strings",
        ),
        id="scalar-only-mutate",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\nonly_mutate = ["src/api/*", 1]\n',
            TypeError,
            "mutmut only_mutate must contain only strings",
        ),
        id="non-string-only-mutate-entry",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\ndo_not_mutate = false\n',
            TypeError,
            "mutmut do_not_mutate must be a string or an array of strings",
        ),
        id="scalar-do-not-mutate",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "pyproject.toml",
            '[tool.mutmut]\nsource_paths = ["src/"]\n'
            'do_not_mutate = ["src/tests/*", 1]\n',
            TypeError,
            "mutmut do_not_mutate must contain only strings",
        ),
        id="non-string-do-not-mutate-entry",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "setup.cfg",
            "[mutmut]\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="setup-cfg-missing-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "setup.cfg",
            "[mutmut]\nsource_paths =\n",
            ValueError,
            "mutmut source_paths must contain at least one path",
        ),
        id="setup-cfg-empty-source-paths",
    ),
    pytest.param(
        InvalidMutmutScopeCase(
            "setup.cfg",
            "[mutmut\nsource_paths = src/\n",
            configparser.Error,
            "setup.cfg",
        ),
        id="malformed-setup-cfg",
    ),
]
