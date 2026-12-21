"""A coverage-venv ``python`` for tests that run Slipcover for real."""

from __future__ import annotations

import shlex
import shutil
import sys
from pathlib import Path


def write_coverage_python(tmp_path: Path) -> tuple[Path, Path]:
    """Write a venv Python that records its argv and runs real slipcover.

    ``run_python.py`` invokes the coverage venv's Python, so a script here is
    the process boundary that observes the coverage argv while still executing
    a genuine Slipcover run. The interpreter is supplied by ``uv`` with the
    same pinned Slipcover the action installs. Returns the script and the argv
    log it appends to.

    The delegated ``uv run`` scrubs the variables this test harness leaks from
    its enclosing session before delegating. A test session started through
    ``uv run --with`` exports its overlay as ``VIRTUAL_ENV`` and exports its
    site-packages through ``PYTHONPATH``; an inherited ``PYTHONPATH`` would
    otherwise resolve pytest from the enclosing environment while Slipcover
    came from this one, mixing two site-packages in a single process. An
    inherited ``PYTEST_XDIST_WORKER`` is worse: Slipcover's pytest plugin
    treats the variable's mere presence as "this process is an xdist worker",
    so the fresh inner pytest would double-activate and abort. The real action
    runs the coverage venv's interpreter from a plain shell, so scrubbing these
    restores that isolation.

    This script is itself reachable as ``python`` on the coverage ``PATH``, so
    ``uv`` must never be left to discover an interpreter: with an empty cache
    its discovery probes the script, which starts ``uv`` again, without limit.
    ``--python`` therefore names the running test's interpreter by resolved
    absolute path, and a marker set before delegating makes a re-entered script
    exit at once.
    """
    real_uv = shutil.which("uv")
    if real_uv is None:
        message = "the test suite requires uv on PATH"
        raise RuntimeError(message)
    interpreter = shlex.quote(str(Path(sys.executable).resolve()))
    argv_log = tmp_path / "coverage-argv.log"
    python = tmp_path / "fake-coverage-python"
    python.write_text(
        f"""#!/usr/bin/env sh
if [ -n "${{GC_FAKE_COVERAGE_PYTHON_ENTERED:-}}" ]; then
    echo "fake coverage python re-entered; refusing to recurse" >&2
    exit 97
fi
export GC_FAKE_COVERAGE_PYTHON_ENTERED=1
printf '%s\\n' "$@" >> '{argv_log}'
exec env -u PYTHONPATH -u VIRTUAL_ENV \\
    -u PYTEST_XDIST_WORKER -u PYTEST_XDIST_WORKER_COUNT \\
    -u PYTEST_XDIST_TESTRUNUID \\
    '{real_uv}' run --no-project --quiet --python {interpreter} \\
    --with 'slipcover==1.1.0' --with pytest --with pytest-xdist \\
    python "$@"
""",
        encoding="utf-8",
    )
    python.chmod(0o755)
    return python, argv_log
