"""Serialize rustup installations across packaging and smoke-test workers.

Use the ``_toolchain_install_lock`` context manager in smoke-test lock fixtures
and through the ``packaging_targets`` re-export in the packaging build helper.
Take an exclusive ``fcntl`` lock on the injected path or, by default, a per-user
file in the temporary directory. Share that directory across workers to
coordinate installations. Proceed without locking when ``fcntl`` is unavailable.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@contextlib.contextmanager
def _toolchain_install_lock(*, lock_path: Path | None = None) -> cabc.Iterator[None]:
    """Serialize rustup toolchain use across xdist workers.

    Concurrent ``rustup toolchain install`` runs of one toolchain race on the
    shared ``~/.rustup`` directory ("Directory not empty"), so workers take an
    exclusive file lock; where ``fcntl`` is unavailable the lock is a no-op.
    An explicit ``lock_path`` supports tests while sharing the same lock identity.
    """
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows
        yield
        return
    # One lock per user: a shared temporary directory may hold another user's
    # file, which this process could not open.
    if lock_path is None:
        lock_path = (
            Path(tempfile.gettempdir())
            / f"shared-actions-rustup-install-{os.getuid()}.lock"
        )
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
