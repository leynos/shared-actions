"""Unit tests for the cargo-mutants run wrapper script.

The shard-boundary and exit-code-meaning tests below kill the
``mutation_run_cargo`` survivors tracked in #342.
"""

from __future__ import annotations

import stat
import sys
import typing as typ

import pytest
from plumbum import local

from test_support.cyclopts_app_support import _invoke_cyclopts_successfully
from workflow_scripts import mutation_run_cargo as run_cargo

if typ.TYPE_CHECKING:
    from pathlib import Path

# The reusable workflows only run on ubuntu-latest; the fake tool shims
# are POSIX shell scripts, so Windows falls through to the real tools.
POSIX_SHIMS_ONLY = pytest.mark.skipif(
    sys.platform == "win32", reason="fake cargo helper emits POSIX sh"
)


@pytest.fixture
def fake_cargo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a fake ``cargo`` on PATH that records arguments.

    The fake writes its arguments to ``cargo-args.txt`` and exits with the
    code named by the ``FAKE_CARGO_EXIT`` environment variable.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_file = tmp_path / "cargo-args.txt"
    script = bin_dir / "cargo"
    script.write_text(
        f'#!/bin/sh\nprintf \'%s\\n\' "$@" > "{args_file}"\n'
        'exit "${FAKE_CARGO_EXIT:-0}"\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:{local.env['PATH']}")
    monkeypatch.setitem(local.env, "PATH", f"{bin_dir}:{local.env['PATH']}")
    return args_file


class TestMainEntry:
    """End-to-end behaviour of the CLI entry point."""

    @POSIX_SHIMS_ONLY
    def test_informative_exit_is_success(
        self,
        fake_cargo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Exit code 2 (missed mutants) does not raise."""
        monkeypatch.setenv("FAKE_CARGO_EXIT", "2")
        monkeypatch.setitem(local.env, "FAKE_CARGO_EXIT", "2")
        monkeypatch.setenv("INPUT_FILES", "src/lib.rs")
        _invoke_cyclopts_successfully(run_cargo.app, [])
        recorded = fake_cargo.read_text(encoding="utf-8").split()
        assert recorded[0] == "mutants"
        assert recorded[-2:] == ["--file", "src/lib.rs"]

    @POSIX_SHIMS_ONLY
    def test_genuine_fault_propagates_exit_code(
        self,
        fake_cargo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Exit code 4 (failing baseline) fails with the same code."""
        monkeypatch.setenv("FAKE_CARGO_EXIT", "4")
        monkeypatch.setitem(local.env, "FAKE_CARGO_EXIT", "4")
        with pytest.raises(SystemExit) as excinfo:
            run_cargo.app([])
        assert excinfo.value.code == 4
        assert fake_cargo.read_text(encoding="utf-8")

    def test_invalid_shard_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A shard index outside the shard count is a usage error."""
        monkeypatch.setenv("INPUT_SHARD", "6")
        monkeypatch.setenv("INPUT_SHARD_COUNT", "6")
        with pytest.raises(SystemExit) as excinfo:
            run_cargo.app([])
        assert excinfo.value.code == 1


class TestClassifyEmptyRun:
    """Separating a clean pass from an empty one."""

    def test_a_run_with_mutants_keeps_its_meaning(self) -> None:
        """The ordinary success path is left alone."""
        success, meaning = run_cargo.classify_empty_run(
            meaning="all mutants caught", enumerated=7, sharded=False, allowed=False
        )

        assert success, "a populated run must stay a pass"
        assert meaning == "all mutants caught", meaning

    def test_an_unknown_inventory_keeps_its_meaning(self) -> None:
        """Not knowing is not the same as knowing there were none."""
        success, meaning = run_cargo.classify_empty_run(
            meaning="all mutants caught", enumerated=None, sharded=False, allowed=False
        )

        assert success, "an unreadable inventory must not fail the run"
        assert meaning == "all mutants caught", meaning

    def test_an_empty_unsharded_run_fails(self, capsys: pytest.CaptureFixture) -> None:
        """The vacuous pass, which is the whole point of this change."""
        success, meaning = run_cargo.classify_empty_run(
            meaning="all mutants caught", enumerated=0, sharded=False, allowed=False
        )

        assert not success, "an empty unsharded run must fail the step"
        assert meaning == run_cargo.NO_MUTANTS, meaning
        with pytest.raises(SystemExit):
            run_cargo.report_outcome(
                result=run_cargo.MutationResult(code=0, enumerated=0, sharded=False),
                output_dir=".",
                allow_no_mutants=False,
            )
        assert "::error title=Mutation testing::" in capsys.readouterr().out, (
            "the failure must be annotated, not merely returned"
        )

    def test_an_empty_shard_is_ordinary(self) -> None:
        """Fewer mutants than shards leaves some shards with nothing."""
        success, meaning = run_cargo.classify_empty_run(
            meaning="all mutants caught", enumerated=0, sharded=True, allowed=False
        )

        assert success, "an empty shard is ordinary and must not fail"
        assert meaning == f"{run_cargo.NO_MUTANTS} in this shard", meaning

    def test_an_empty_run_the_caller_expects_is_reported_not_hidden(
        self, capsys: pytest.CaptureFixture
    ) -> None:
        """Opting out changes the verdict, never the report.

        The outcome still says no mutants were found, so a caller who set
        the flag once cannot later mistake an empty lane for a working one.
        """
        success, meaning = run_cargo.classify_empty_run(
            meaning="all mutants caught", enumerated=0, sharded=False, allowed=True
        )

        assert success, "the opt-out must change the verdict"
        assert meaning == f"{run_cargo.NO_MUTANTS} (allowed)", meaning
        run_cargo.report_outcome(
            result=run_cargo.MutationResult(code=0, enumerated=0, sharded=False),
            output_dir=".",
            allow_no_mutants=True,
        )
        assert "::notice title=Mutation testing::" in capsys.readouterr().out, (
            "the opt-out must still announce that nothing was found"
        )


class TestEmptyRunEndToEnd:
    """The empty run through the CLI entry point."""

    @staticmethod
    def _write_inventory(tmp_path: Path, entries: str) -> None:
        """Write *entries* to the mutants.json inventory under *tmp_path*."""
        inventory = tmp_path / "mutants.out" / "mutants.json"
        inventory.parent.mkdir(parents=True, exist_ok=True)
        inventory.write_text(entries, encoding="utf-8")

    @POSIX_SHIMS_ONLY
    def test_an_empty_run_fails_the_step(
        self,
        fake_cargo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """cargo-mutants exits 0; the step must not."""
        self._write_inventory(tmp_path, "[]")
        monkeypatch.chdir(tmp_path)

        with pytest.raises(SystemExit) as excinfo:
            run_cargo.app([])

        assert excinfo.value.code == 1, excinfo.value.code
        assert fake_cargo.read_text(encoding="utf-8"), "cargo must have run"

    @POSIX_SHIMS_ONLY
    def test_an_empty_run_passes_when_the_caller_allows_it(
        self,
        fake_cargo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ) -> None:
        """The opt-out reaches the classifier from the environment."""
        self._write_inventory(tmp_path, "[]")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("INPUT_ALLOW_NO_MUTANTS", "true")

        _invoke_cyclopts_successfully(run_cargo.app, [])

        output = capsys.readouterr().out
        assert "mutation_cargo_outcome=no mutants found (allowed)" in output, output
        assert fake_cargo.read_text(encoding="utf-8")

    @POSIX_SHIMS_ONLY
    def test_a_populated_run_still_passes(
        self,
        fake_cargo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ) -> None:
        """The change must not redden a lane that is doing its job."""
        self._write_inventory(tmp_path, '[{"function": "a"}]')
        monkeypatch.chdir(tmp_path)

        _invoke_cyclopts_successfully(run_cargo.app, [])

        output = capsys.readouterr().out
        assert "mutation_cargo_outcome=all mutants caught" in output, output
        assert fake_cargo.read_text(encoding="utf-8"), "cargo must have run"


class TestResolveOutputDir:
    """Finding where cargo-mutants will write its inventory."""

    def test_it_defaults_to_the_crate_directory(self) -> None:
        """With no override, mutants.out sits beside the crate."""
        assert run_cargo.resolve_output_dir("crates/thing", ["mutants"]) == (
            "crates/thing"
        ), "the crate directory is the default output location"

    @pytest.mark.parametrize(
        "arguments",
        [
            ["mutants", "--output", "out/elsewhere"],
            ["mutants", "--output=out/elsewhere"],
        ],
        ids=["separate", "joined"],
    )
    def test_it_honours_an_output_override(self, arguments: list[str]) -> None:
        """A caller can move mutants.out through extra-args.

        Reading the default location regardless would find no inventory,
        report it as unknown, and hand the empty run back its clean pass.
        """
        assert run_cargo.resolve_output_dir(".", arguments) == "out/elsewhere", (
            f"--output must be honoured; arguments were {arguments!r}"
        )

    @pytest.mark.parametrize(
        "arguments",
        [
            ["mutants", "--output", "out/first", "--output", "out/second"],
            ["mutants", "--output=out/first", "--output=out/second"],
            ["mutants", "--output", "out/first", "--output=out/second"],
            ["mutants", "--output=out/first", "--output", "out/second"],
        ],
        ids=[
            "both-separate",
            "both-joined",
            "separate-then-joined",
            "joined-then-separate",
        ],
    )
    def test_the_last_override_wins(self, arguments: list[str]) -> None:
        """As it does for cargo-mutants itself.

        Each spelling is covered on both sides, because a resolver that
        kept the first of one form and the last of the other would pass a
        single mixed case while still reading the wrong directory.
        """
        assert run_cargo.resolve_output_dir(".", arguments) == "out/second", (
            f"the last --output must win; arguments were {arguments!r}"
        )


class TestEmptyRunWithRelocatedOutput:
    """The inventory must be found where the caller put it."""

    @POSIX_SHIMS_ONLY
    def test_an_empty_run_still_fails_when_output_is_relocated(
        self,
        fake_cargo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The regression Codex found: --output must not restore the pass."""
        elsewhere = tmp_path / "elsewhere"
        inventory = elsewhere / "mutants.out" / "mutants.json"
        inventory.parent.mkdir(parents=True)
        inventory.write_text("[]", encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("INPUT_EXTRA_ARGS", f"--output {elsewhere}")

        with pytest.raises(SystemExit) as excinfo:
            run_cargo.app([])

        assert excinfo.value.code == 1, excinfo.value.code
        assert fake_cargo.read_text(encoding="utf-8"), "cargo must have run"
