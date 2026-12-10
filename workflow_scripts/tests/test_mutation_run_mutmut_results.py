"""Parsing, rendering, and command-construction tests for the mutmut runner."""

from __future__ import annotations

from workflow_scripts import mutation_run_mutmut as run_mutmut
from workflow_scripts.tests.mutation_run_mutmut_support import RESULTS_TEXT


class TestParseResults:
    """Parsing of ``mutmut results --all true`` output."""

    def test_result_lines_parse_and_noise_is_ignored(self) -> None:
        """Result lines parse; warnings and blanks are skipped."""
        results = run_mutmut.parse_results(RESULTS_TEXT)
        assert [result.status for result in results] == [
            "killed",
            "survived",
            "no tests",
            "timeout",
        ], "each result line should parse to its status with noise skipped"
        assert results[1].name == "mypkg.calc.x_clamp__mutmut_1", (
            "parsed results should retain the mutant name"
        )

    def test_names_with_spaces_are_treated_as_noise(self) -> None:
        """A ``name: status`` line whose name has a space is not a result."""
        assert run_mutmut.parse_results("foo bar__mutmut_2: survived") == [], (
            "a spaced name should be rejected as noise, not parsed as a mutant"
        )

    def test_counts_group_by_status(self) -> None:
        """Status counts aggregate across mutants."""
        results = run_mutmut.parse_results(RESULTS_TEXT)
        assert run_mutmut.count_statuses(results) == {
            "killed": 1,
            "survived": 1,
            "no tests": 1,
            "timeout": 1,
        }, "status counts should aggregate across mutants"

    def test_counts_accumulate_repeated_status(self) -> None:
        """A status seen twice is counted twice, not reset to one."""
        results = [
            run_mutmut.MutantResult(name="a__mutmut_1", status="killed"),
            run_mutmut.MutantResult(name="b__mutmut_1", status="killed"),
        ]
        assert run_mutmut.count_statuses(results) == {"killed": 2}, (
            "repeated statuses should accumulate rather than reset"
        )


class TestRenderSummary:
    """Markdown rendering of mutmut results."""

    def test_survivor_table_lists_survived_and_untested(self) -> None:
        """Survived and no-tests mutants appear in the table."""
        rendered = run_mutmut.render_summary(run_mutmut.parse_results(RESULTS_TEXT))
        assert "## Mutation testing results (mutmut)" in rendered, (
            "the summary should carry the mutmut results heading"
        )
        assert "- **killed:** 1" in rendered, "the summary should list the killed count"
        assert "| `mypkg.calc.x_clamp__mutmut_1` | survived |" in rendered, (
            "survived mutants should appear in the survivor table"
        )
        assert "| `mypkg.calc.x_clamp__mutmut_2` | no tests |" in rendered, (
            "no-tests mutants should appear in the survivor table"
        )
        assert "x_read__mutmut_3" not in rendered.split("Surviving mutants")[1], (
            "timed-out mutants should not appear in the survivor table"
        )

    def test_exact_markdown_layout(self) -> None:
        """The rendered Markdown matches the contracted layout byte-for-byte."""
        results = [
            run_mutmut.MutantResult(name="pkg.mod.x_f__mutmut_1", status="killed"),
            run_mutmut.MutantResult(name="pkg.mod.x_f__mutmut_2", status="killed"),
            run_mutmut.MutantResult(name="pkg.mod.x_g__mutmut_1", status="survived"),
            run_mutmut.MutantResult(name="pkg.mod.x_h__mutmut_1", status="no tests"),
        ]
        expected = (
            "## Mutation testing results (mutmut)\n"
            "\n"
            "- **killed:** 2\n"
            "- **no tests:** 1\n"
            "- **survived:** 1\n"
            "\n"
            "### Surviving mutants\n"
            "\n"
            "Inspect a survivor with `uv run mutmut show <name>`.\n"
            "\n"
            "| Mutant | Status |\n"
            "| ------ | ------ |\n"
            "| `pkg.mod.x_g__mutmut_1` | survived |\n"
            "| `pkg.mod.x_h__mutmut_1` | no tests |\n"
        )
        assert run_mutmut.render_summary(results) == expected, (
            "the summary Markdown should match the contracted layout exactly"
        )

    def test_empty_results_render_message(self) -> None:
        """No mutants yields the exact explanatory message."""
        assert (
            run_mutmut.render_summary([])
            == "## Mutation testing results (mutmut)\n\nNo mutants were tested.\n"
        ), "empty results should render the exact explanatory message"


class TestMutmutCommand:
    """Construction of the ``uv run --with`` argument prefix.

    Kills the ``uv run --with`` argv-contract survivors tracked in #341.
    """

    def test_pins_version_and_subcommands(self) -> None:
        """The prefix injects the pinned mutmut and the run subcommand."""
        assert run_mutmut._mutmut_command("3.6.0") == [
            "run",
            "--with",
            "mutmut==3.6.0",
            "mutmut",
        ], "the uv prefix should pin the requested mutmut version verbatim"
