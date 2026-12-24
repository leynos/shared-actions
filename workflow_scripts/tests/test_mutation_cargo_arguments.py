"""Check pure Cargo argument construction and mutation exit-code contracts.

These retained boundary cases complement the typed adapter tests and kill the
argument and exit-classification survivors tracked in issue #342.
"""

from __future__ import annotations

import itertools
import pathlib

import pytest

from workflow_scripts import mutation_run_cargo as run_cargo


class TestBuildArguments:
    """Construction of the cargo-mutants argument list."""

    def test_defaults_produce_minimal_invocation(self) -> None:
        """Defaults yield an unscoped, unsharded root run."""
        assert run_cargo.build_arguments(run_cargo.MutantsInvocation()) == [
            "mutants",
            "--in-place",
            "--timeout-multiplier",
            "3",
        ], "The default invocation should emit only the unscoped run arguments"

    def test_files_become_repeated_file_arguments(self) -> None:
        """Each scoped file adds a ``--file`` argument."""
        arguments = run_cargo.build_arguments(
            run_cargo.MutantsInvocation(files=("src/a.rs", "src/b.rs"))
        )
        assert arguments[-4:] == ["--file", "src/a.rs", "--file", "src/b.rs"], (
            "Each requested source file should emit its own --file argument"
        )

    def test_shard_boundary_at_two_emits_shard(self) -> None:
        """A shard-count of exactly two still emits ``--shard`` (boundary).

        Kills the shard-count boundary survivors tracked in #342.
        """
        arguments = run_cargo.build_arguments(
            run_cargo.MutantsInvocation(shard=0, shard_count=2)
        )
        assert "--shard" in arguments, "shard-count 2 should still emit --shard"
        assert arguments[arguments.index("--shard") + 1] == "0/2", (
            "the shard argument should read index/count"
        )

    def test_single_shard_omits_shard(self) -> None:
        """A shard-count of one leaves ``--shard`` out (boundary).

        Kills the shard-count boundary survivors tracked in #342.
        """
        arguments = run_cargo.build_arguments(
            run_cargo.MutantsInvocation(shard=0, shard_count=1)
        )
        assert "--shard" not in arguments, "shard-count 1 should not emit --shard"

    def test_shard_and_dir_and_excludes(self) -> None:
        """Sharding, target dir, and exclude globs are all emitted."""
        arguments = run_cargo.build_arguments(
            run_cargo.MutantsInvocation(
                shard=2,
                shard_count=6,
                target_dir="testkit",
                exclude_globs=("src/examples.rs", "src/test_helpers.rs"),
            )
        )
        assert arguments[4:6] == ["--dir", "testkit"], (
            "The selected crate directory should precede shard options"
        )
        assert arguments[6:8] == ["--shard", "2/6"], (
            "The selected shard should retain its index/count encoding"
        )
        assert _option_values(arguments, "--exclude") == [
            "src/examples.rs",
            "testkit/src/examples.rs",
            "src/test_helpers.rs",
            "testkit/src/test_helpers.rs",
        ], "Each excluded glob should be matched from the crate and the repository"

    def test_extra_args_are_shell_lexed(self) -> None:
        """Extra arguments append verbatim after shell lexing."""
        arguments = run_cargo.build_arguments(
            run_cargo.MutantsInvocation(extra_args=("--all-features", "-v"))
        )
        assert arguments[-2:] == ["--all-features", "-v"], (
            "Extra arguments should follow the generated mutation options"
        )


class TestInterpretExitCode:
    """Classification of cargo-mutants exit codes."""

    @pytest.mark.parametrize(
        ("code", "meaning"),
        [(0, "all mutants caught"), (2, "missed mutants"), (3, "test timeouts")],
    )
    def test_informative_codes_succeed(self, code: int, meaning: str) -> None:
        """Informative codes succeed and report their exact contract meaning."""
        success, actual = run_cargo.interpret_exit_code(code)
        assert success, f"code {code} should be classified as informative success"
        assert actual == meaning, (
            f"code {code} should map to the exact meaning {meaning!r}"
        )

    @pytest.mark.parametrize(
        ("code", "meaning"),
        [
            (1, "usage error"),
            (4, "baseline tests failing"),
            (70, "internal error"),
            (99, "unexpected exit code"),
        ],
    )
    def test_fault_codes_fail(self, code: int, meaning: str) -> None:
        """Faults report their exact meaning; unknown codes fall back verbatim."""
        success, actual = run_cargo.interpret_exit_code(code)
        assert not success, f"code {code} should be classified as a fault"
        assert actual == meaning, (
            f"code {code} should map to the exact meaning {meaning!r}"
        )


def _option_values(arguments: list[str], option: str) -> list[str]:
    """Return the value that follows each occurrence of an option."""
    return [value for name, value in itertools.pairwise(arguments) if name == option]


@pytest.mark.parametrize("workspace", ["crates/nursery/store", "crates/nursery", "."])
def test_a_changed_file_is_named_from_any_workspace_root(workspace: str) -> None:
    """The file is found whichever parent directory is the workspace root.

    cargo-mutants matches files against paths relative to that root.
    """
    target = pathlib.PurePosixPath("crates/nursery/store")
    arguments = run_cargo.build_arguments(
        run_cargo.MutantsInvocation(target_dir=str(target), files=("src/lib.rs",))
    )

    expected = (target / "src/lib.rs").relative_to(workspace)

    assert str(expected) in _option_values(arguments, "--file")


@pytest.mark.parametrize("workspace", ["crates/nursery/store", "crates/nursery", "."])
def test_an_exclusion_applies_from_any_workspace_root(workspace: str) -> None:
    """An excluded file stays excluded wherever the workspace root is."""
    target = pathlib.PurePosixPath("crates/nursery/store")
    invocation = run_cargo.MutantsInvocation(
        target_dir=str(target), exclude_globs=("src/helpers/**",)
    )

    arguments = run_cargo.build_arguments(invocation)

    expected = (target / "src/helpers/**").relative_to(workspace)
    assert str(expected) in _option_values(arguments, "--exclude")


def test_an_exclusion_without_a_directory_is_passed_unchanged() -> None:
    """cargo-mutants already matches a bare file name at any depth."""
    invocation = run_cargo.MutantsInvocation(
        target_dir="testkit", exclude_globs=("helpers.rs",)
    )

    arguments = run_cargo.build_arguments(invocation)

    assert _option_values(arguments, "--exclude") == ["helpers.rs"]


@pytest.mark.parametrize("option", ["--file", "--exclude"])
def test_a_directory_name_is_matched_literally(option: str) -> None:
    """Glob characters in a directory name are escaped, not interpreted."""
    invocation = run_cargo.MutantsInvocation(
        target_dir="a[b{c}*?", files=("src/*.rs",), exclude_globs=("src/*.rs",)
    )

    arguments = run_cargo.build_arguments(invocation)

    assert _option_values(arguments, option) == [
        "src/*.rs",
        "a[[]b[{]c[}][*][?]/src/*.rs",
    ]


def test_a_nested_crate_keeps_its_results_beside_it() -> None:
    """Results go where the workflow collects them, not to the workspace root."""
    invocation = run_cargo.MutantsInvocation(target_dir="crates/nursery/store")

    arguments = run_cargo.build_arguments(invocation)

    assert _option_values(arguments, "--output") == ["crates/nursery/store"]


@pytest.mark.parametrize(
    "extra", [("--output", "out"), ("--output=out",), ("-o", "out")]
)
def test_a_caller_can_still_choose_the_output_directory(extra: tuple[str, ...]) -> None:
    """cargo-mutants refuses a repeated option, so the caller's choice stands alone."""
    invocation = run_cargo.MutantsInvocation(target_dir="testkit", extra_args=extra)

    arguments = run_cargo.build_arguments(invocation)

    chosen = [name for name in arguments if name.startswith(("--output", "-o"))]
    assert chosen == [extra[0]], "only the caller's own option may appear"
