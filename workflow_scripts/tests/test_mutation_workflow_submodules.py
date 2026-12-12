"""Contracts for the caller checkout in the mutation-cargo workflow.

The workflow checks out the caller repository in the ``detect`` job and in
every ``mutants`` shard. A caller that vendors a build-graph dependency as a
git submodule needs those checkouts to populate it, so both forward the
``submodules`` input to ``actions/checkout`` (issue #363).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import typing as typ

import pytest
from _mutation_workflow_test_support import (
    WORKFLOW_NAMES,
    WORKFLOWS_DIR,
    jobs,
    load_workflow,
    steps,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


CALLER_CHECKOUT_STEP = "Checkout caller repository"
SUBMODULES_EXPR = "${{ inputs.submodules }}"
_SUBMODULES_EXPRESSION = re.compile(r"\$\{\{\s*inputs\.submodules\s*\}\}")
_SUBMODULES_MODES = frozenset({"false", "true", "recursive"})

pytestmark = pytest.mark.skipif(
    not all((WORKFLOWS_DIR / name).exists() for name in WORKFLOW_NAMES),
    reason="workflow files not present in this working copy (e.g. inside "
    "mutmut's mutants/ sandbox, which does not copy .github/)",
)


def _workflow_call_inputs(path: Path) -> dict[str, dict[str, object]]:
    """Return a workflow's ``workflow_call`` inputs mapping."""
    document = typ.cast("dict[str, object]", load_workflow(path))
    # PyYAML applies YAML 1.1, where an unquoted `on:` key parses as True.
    triggers = typ.cast("dict[str, object]", document.get("on", document.get(True)))
    call = typ.cast("dict[str, object]", triggers["workflow_call"])
    inputs = typ.cast("dict[str, dict[str, object]]", call["inputs"])
    assert isinstance(inputs, dict), f"{path.name} must declare inputs"
    return inputs


def test_a_duplicate_submodules_key_is_refused(tmp_path: Path) -> None:
    """The contract layer refuses two declarations of the same input."""
    path = tmp_path / "duplicate.yml"
    path.write_text(
        "on:\n"
        "  workflow_call:\n"
        "    inputs:\n"
        "      submodules:\n"
        "        type: string\n"
        "      submodules:\n"
        "        type: string\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate key"):
        _workflow_call_inputs(path)


def test_mutation_cargo_declares_submodules_input() -> None:
    """The submodules input is an opt-in string defaulting to ``"false"``.

    ``recursive`` has to remain expressible, so the input is a string rather
    than a boolean. The default must stay the string ``"false"``: a ``true``
    default would start checking out submodules for every existing caller.
    """
    inputs = _workflow_call_inputs(WORKFLOWS_DIR / "mutation-cargo.yml")
    declaration = inputs.get("submodules")
    assert isinstance(declaration, dict), (
        "mutation-cargo.yml must declare a submodules input"
    )
    assert declaration.get("type") == "string", (
        "submodules must be a string so 'recursive' is accepted"
    )
    assert declaration.get("default") == "false", (
        "submodules default must stay the string 'false' so the input is opt-in"
    )


def _caller_checkouts() -> list[tuple[str, dict[str, object]]]:
    """Return each job's ``Checkout caller repository`` step."""
    return [
        (job_name, step)
        for job_name, job in jobs("mutation-cargo.yml").items()
        for step in steps(job)
        if step.get("name") == CALLER_CHECKOUT_STEP
    ]


def test_caller_checkout_forwards_submodules_input() -> None:
    """Every caller checkout in mutation-cargo forwards the submodules input.

    A caller that vendors a build-graph dependency as a git submodule (a
    Cargo path dependency under ``third_party/``, say) needs the submodule
    directory populated for the unmutated baseline to build. The checkout
    defaults to no submodules, so each ``Checkout caller repository`` step
    must forward the ``submodules`` input to ``actions/checkout`` (issue
    #363).
    """
    checkouts = _caller_checkouts()
    assert checkouts, "mutation-cargo.yml must check out the caller repository"
    expected_jobs = {"detect", "mutants"}
    actual_jobs = {job_name for job_name, _ in checkouts}
    assert actual_jobs == expected_jobs, (
        "mutation-cargo.yml caller checkouts must appear in exactly the detect "
        f"and mutants jobs, got {sorted(actual_jobs)!r}"
    )
    for job_name, step in checkouts:
        uses = step.get("uses")
        assert isinstance(uses, str), (
            f"mutation-cargo.yml:{job_name} caller checkout must set `uses`"
        )
        assert uses.startswith("actions/checkout@"), (
            f"mutation-cargo.yml:{job_name} caller checkout must use actions/checkout"
        )
        params = step.get("with")
        assert isinstance(params, dict), (
            f"mutation-cargo.yml:{job_name} caller checkout must set `with`"
        )
        assert params.get("submodules") == SUBMODULES_EXPR, (
            f"mutation-cargo.yml:{job_name} caller checkout must forward "
            f"the submodules input (issue #363), got "
            f"{params.get('submodules')!r}"
        )


#: Git identity for the fixture commits, kept off any caller's configuration.
_FIXTURE_IDENTITY = (
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=fixture@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(*args: str, cwd: Path) -> None:
    """Run git in *cwd* with file transport allowed and fail on error."""
    git = shutil.which("git")
    if git is None:  # pragma: no cover - environment guard
        pytest.skip("git not found on PATH")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_CONFIG_")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "protocol.file.allow"
    env["GIT_CONFIG_VALUE_0"] = "always"
    completed = subprocess.run(  # noqa: S603,TID251 - local fixture repositories.
        [git, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        f"git {' '.join(args)} failed:\n{completed.stderr}"
    )


def _commit_file(repo: Path, name: str) -> None:
    """Write *name* into *repo* and commit it."""
    (repo / name).write_text(f"{name}\n", encoding="utf-8")
    _git("add", name, cwd=repo)
    _git(*_FIXTURE_IDENTITY, "commit", "-q", "-m", f"Add {name}", cwd=repo)


def _init_repo(path: Path, name: str) -> None:
    """Create a repository at *path* holding an initial commit."""
    path.mkdir()
    _git("init", "-q", "-b", "main", cwd=path)
    _commit_file(path, f"{name}.txt")


def _fixture_caller(tmp_path: Path) -> Path:
    """Create caller → dep → nested repositories and return the caller.

    The dependency carries a nested submodule, which is what distinguishes
    the top-level ``'true'`` mode from ``recursive``.
    """
    nested = tmp_path / "nested"
    _init_repo(nested, "nested")

    dep = tmp_path / "dep"
    _init_repo(dep, "dep")
    _git("submodule", "add", "--quiet", nested.as_posix(), "nested-dep", cwd=dep)
    _git(*_FIXTURE_IDENTITY, "commit", "-q", "-m", "Vendor nested", cwd=dep)

    caller = tmp_path / "caller"
    _init_repo(caller, "caller")
    _git("submodule", "add", "--quiet", dep.as_posix(), "third_party/dep", cwd=caller)
    _git(*_FIXTURE_IDENTITY, "commit", "-q", "-m", "Vendor dep", cwd=caller)
    return caller


def _resolve_submodules(declared: object, mode: str) -> str:
    """Resolve the declared checkout value for *mode* and validate it."""
    assert isinstance(declared, str), "caller checkout must declare submodules"
    resolved = _SUBMODULES_EXPRESSION.sub(mode, declared).strip()
    assert "${{" not in resolved, (
        f"an unresolved expression reaches actions/checkout: {declared!r}"
    )
    assert resolved in _SUBMODULES_MODES, f"unexpected submodules value: {resolved!r}"
    return resolved


def _clone_like_checkout(caller: Path, mode: str, destination: Path) -> None:
    """Clone *caller* the way ``actions/checkout`` does for *mode*."""
    _git(
        "clone",
        "--quiet",
        "--recurse-submodules" if mode == "recursive" else "--no-recurse-submodules",
        caller.as_posix(),
        destination.as_posix(),
        cwd=destination.parent,
    )
    if mode == "true":
        # actions/checkout initializes top-level submodules without
        # `--recursive` when `submodules` is `true` rather than `recursive`.
        _git("submodule", "update", "--init", "--quiet", cwd=destination)


def _detect_checkout_params() -> dict[str, object]:
    """Return the ``with`` mapping of the detect job's caller checkout."""
    checkouts = [step for job_name, step in _caller_checkouts() if job_name == "detect"]
    assert len(checkouts) == 1, "detect must check out the caller repository once"
    params = checkouts[0].get("with")
    assert isinstance(params, dict), "detect caller checkout must set `with`"
    return typ.cast("dict[str, object]", params)


@pytest.mark.parametrize(
    ("mode", "dep_populated", "nested_populated"),
    [
        pytest.param("false", False, False, id="false"),
        pytest.param("true", True, False, id="top-level"),
        pytest.param("recursive", True, True, id="recursive"),
    ],
)
def test_the_forwarded_mode_populates_a_real_checkout(
    tmp_path: Path, mode: str, *, dep_populated: bool, nested_populated: bool
) -> None:
    """The forwarded mode populates a real checkout as documented.

    Act bind-mounts this checkout, so ``actions/checkout`` sees an existing
    work tree there and cannot demonstrate submodule cloning. This is the
    non-act behavioural counterpart: it takes the value the workflow forwards
    to ``actions/checkout``, resolves it against *mode*, and drives a real
    clone of a caller fixture whose dependency has a nested submodule.
    ``'true'`` initializes top-level submodules only; ``recursive`` also
    initializes their nested ones; ``'false'`` clones none.
    """
    caller = _fixture_caller(tmp_path)
    resolved = _resolve_submodules(_detect_checkout_params()["submodules"], mode)
    checkout = tmp_path / f"checkout-{mode}"
    _clone_like_checkout(caller, resolved, checkout)

    dep_file = checkout / "third_party" / "dep" / "dep.txt"
    nested_file = dep_file.parent / "nested-dep" / "nested.txt"
    assert dep_file.is_file() == dep_populated, (
        f"submodules={resolved} population of the top-level dependency is "
        f"wrong (expected {dep_populated})"
    )
    assert nested_file.is_file() == nested_populated, (
        f"submodules={resolved} population of the nested submodule is wrong "
        f"(expected {nested_populated})"
    )
