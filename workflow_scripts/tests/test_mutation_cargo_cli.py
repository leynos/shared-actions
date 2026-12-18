"""Check the plain invocation domain and its workflow command facade.

A fresh interpreter blocks both runtime frameworks while importing target
values. Package callers retain the command adapter's public type identities.
"""

from __future__ import annotations

import pathlib
import sys

import pytest
from plumbum import local

from workflow_scripts.mutation_cargo_command import (
    InvalidShardCountError,
    InvalidShardIndexError,
    MutantsInvocation,
)
from workflow_scripts.mutation_cargo_invocation import (
    InvalidShardCountError as DomainShardCountError,
)
from workflow_scripts.mutation_cargo_invocation import (
    InvalidShardIndexError as DomainShardIndexError,
)
from workflow_scripts.mutation_cargo_invocation import (
    MutantsInvocation as DomainInvocation,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_domain_target_loads_without_runtime_frameworks() -> None:
    """Import target values while both CLI and command frameworks are blocked."""
    source = (
        "import sys\n"
        "sys.modules['cyclopts'] = None\n"
        "sys.modules['plumbum'] = None\n"
        "sys.modules['plumbum.commands'] = None\n"
        "sys.modules['plumbum.commands.base'] = None\n"
        "from workflow_scripts.mutation_cargo_invocation import MutantsInvocation\n"
        "print(MutantsInvocation(files=('src/lib.rs',)).files[0])\n"
    )
    python = local[sys.executable].with_cwd(str(ROOT))
    output = python("-c", source)
    assert output.strip() == "src/lib.rs", (
        "The framework-independent target must retain explicit values"
    )


def test_command_adapter_reexports_domain_types_by_identity() -> None:
    """Package callers keep the established class identities after extraction."""
    assert MutantsInvocation is DomainInvocation, "Invocation facade must be identical"
    assert InvalidShardCountError is DomainShardCountError, (
        "Shard-count errors must retain the established type identity"
    )
    assert InvalidShardIndexError is DomainShardIndexError, (
        "Shard-index errors must retain the established type identity"
    )


@pytest.mark.parametrize(
    ("shard", "count", "error_type", "message"),
    [
        (0, 0, InvalidShardCountError, "shard count must be at least 1, got 0"),
        (0, -1, InvalidShardCountError, "shard count must be at least 1, got -1"),
        (-1, 2, InvalidShardIndexError, "shard index must be in [0, 2), got -1"),
        (2, 2, InvalidShardIndexError, "shard index must be in [0, 2), got 2"),
        (3, 2, InvalidShardIndexError, "shard index must be in [0, 2), got 3"),
    ],
    ids=["zero-count", "negative-count", "negative-index", "end-index", "past-end"],
)
def test_domain_target_rejects_invalid_shard(
    shard: int,
    count: int,
    error_type: type[ValueError],
    message: str,
) -> None:
    """Python construction raises a typed error for invalid shard bounds."""
    with pytest.raises(error_type) as raised:
        MutantsInvocation(shard=shard, shard_count=count)
    assert str(raised.value) == message, (
        "Constructor errors must retain the established shard diagnostic"
    )


def test_domain_target_accepts_last_shard() -> None:
    """The last index below the count remains a valid matrix target."""
    target = MutantsInvocation(shard=1, shard_count=2)
    assert (target.shard, target.shard_count) == (1, 2), (
        "Construction must retain valid boundary values"
    )
