"""Check storage admission against independent capacities and device identities.

Each generated layout uses real root device metadata and synthetic volume
observations. Explicit boundary examples cover each budget on its own.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from containers.paralegal import preflight

_BUDGETS = {"builder": 36 << 30, "work": 16 << 30, "reports": 2 << 30}
_ROOT = Path(__file__).parent
_DEVICES = (_ROOT.stat().st_dev, -1, -2, -3)


def _check_layout(devices: tuple[int, ...], sizes: dict[str, int]) -> None:
    """Compare the real storage check with the independent layout invariant."""
    observations = {
        name: (device, sizes[name])
        for name, device in zip(_BUDGETS, devices, strict=True)
    }
    distinct = len({_DEVICES[0], *devices}) == 4
    bounded = all(1 <= sizes[name] <= limit for name, limit in _BUDGETS.items())

    def volume(path: Path) -> tuple[int, int]:
        """Look up one synthetic device observation."""
        return observations[path.name]

    if bounded and distinct:
        actual = preflight._inspect_storage(_ROOT, volume)
        assert actual == sizes, "valid layout rejected"
    else:
        with pytest.raises(ValueError, match="volume"):
            preflight._inspect_storage(_ROOT, volume)


@pytest.mark.parametrize("name", list(_BUDGETS))
def test_storage_boundaries(name: str) -> None:
    """Exercise all four boundary values with otherwise valid observations.

    Parameters
    ----------
    name : str
        Volume whose capacity varies independently.
    """
    limit = _BUDGETS[name]
    for size in (0, 1, limit, limit + 1):
        _check_layout(_DEVICES[1:], {**_BUDGETS, name: size})


@given(
    devices=st.lists(st.sampled_from(_DEVICES), min_size=3, max_size=3),
    sizes=st.fixed_dictionaries(
        {
            name: st.one_of(
                st.sampled_from([0, 1, limit, limit + 1]),
                st.integers(min_value=0, max_value=2 * limit),
            )
            for name, limit in _BUDGETS.items()
        }
    ),
)
def test_storage_layout(devices: list[int], sizes: dict[str, int]) -> None:
    """Accept exactly distinct devices with capacities inside every budget.

    Parameters
    ----------
    devices : list[int]
        Generated device identities including possible root collisions.
    sizes : dict[str, int]
        Generated capacities in bytes, keyed by mount name.
    """
    _check_layout(tuple(devices), sizes)
    # Isolate device collisions even when generated sizes would fail first.
    _check_layout(tuple(devices), _BUDGETS)
