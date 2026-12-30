"""Property-based tests for the mutation workflow helper scripts.

These complement the example-based unit tests with range invariants over
CSV splitting, file bucketing, module-glob translation, mutmut results
scope and workflow-input filtering, results parsing, and outcome counting.
Filesystem-bound behaviour (git scans, artefact merging) stays example-based
because Hypothesis does not mix with function-scoped fixtures such as
``tmp_path``.
"""

from __future__ import annotations

import io
from unittest import mock

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from workflow_scripts import graphql_client, mutation_capture
from workflow_scripts import mutation_detect_changes as detect
from workflow_scripts import mutation_run_mutmut as run_mutmut
from workflow_scripts import mutation_summarize_cargo as summarize

SEGMENT = st.from_regex(r"[a-z][a-z0-9_]{0,7}", fullmatch=True)
STATUS = st.sampled_from(["killed", "survived", "no tests", "timeout", "suspicious"])
COUNTED = st.sampled_from(["CaughtMutant", "MissedMutant", "Timeout", "Unviable"])
TEST_LIKE_FILE = st.one_of(
    st.tuples(SEGMENT, SEGMENT).map(lambda parts: f"src/{parts[0]}/test_{parts[1]}.py"),
    st.tuples(SEGMENT, SEGMENT).map(lambda parts: f"src/{parts[0]}/{parts[1]}_test.py"),
    st.tuples(SEGMENT, SEGMENT).map(
        lambda parts: f"src/{parts[0]}/tests/{parts[1]}.py"
    ),
    st.tuples(SEGMENT, SEGMENT).map(lambda parts: f"src/{parts[0]}/test/{parts[1]}.py"),
)
TEST_ONLY_FILE = st.one_of(
    st.just("conftest.py"),
    SEGMENT.map(lambda name: f"test_{name}.py"),
    SEGMENT.map(lambda name: f"{name}_test.py"),
    SEGMENT.map(lambda name: f"tests/{name}.py"),
    SEGMENT.map(lambda name: f"test/{name}.py"),
)
INPUT_SUFFIX = st.from_regex(r"[A-Z][A-Z0-9_]{0,15}", fullmatch=True)
OTHER_ENV_NAME = st.tuples(
    st.sampled_from(["GH", "OTHER", "PATH", "INPUTS", "input"]), SEGMENT
).map(lambda parts: f"{parts[0]}_{parts[1]}")


@given(failures=st.integers(min_value=0))
def test_retry_budget_and_backoff(failures: int) -> None:
    """A success stops the schedule early, and exhaustion never sleeps again."""
    delays: list[float] = []
    replies = [None] * min(failures, 4) + [httpx.Response(200, json={"data": {}})]
    with mock.patch.object(
        graphql_client, "_execute_graphql_attempt", side_effect=replies
    ) as attempt:
        if failures >= 4:
            with pytest.raises(SystemExit) as error:
                graphql_client.request_graphql(
                    "example", "query {}", {}, sleep=delays.append
                )
            assert error.value.code == 1
        else:
            assert (
                graphql_client.request_graphql(
                    "example", "query {}", {}, sleep=delays.append
                )
                == {}
            )
    assert attempt.call_count == min(failures + 1, 4)
    assert delays == [1, 2, 4][:failures]


@given(
    extras=st.lists(SEGMENT, unique=True, max_size=8),
    include_root=st.booleans(),
)
def test_scoped_matrix_orders_root_first_then_alphabetically(
    extras: list[str],
    *,
    include_root: bool,
) -> None:
    """Root leads every scoped matrix and remaining targets are alphabetical."""
    targets = [*extras, *(["."] if include_root else [])]
    buckets = {target: [f"{target}/src/lib.rs"] for target in reversed(targets)}
    entries = detect.scoped_run_matrix(buckets)
    expected = sorted(targets, key=lambda target: (target != ".", target))
    assert [entry.dir for entry in entries] == expected


@given(tokens=st.lists(SEGMENT, max_size=8))
def test_split_csv_round_trips_clean_tokens(tokens: list[str]) -> None:
    """Joining tokens with padded commas and splitting returns them."""
    joined = " , ".join(tokens)
    assert detect.split_csv(joined) == tuple(tokens)


@given(
    root_files=st.lists(SEGMENT.map(lambda s: f"src/{s}.rs"), max_size=5),
    extra_files=st.lists(SEGMENT.map(lambda s: f"extra/src/{s}.rs"), max_size=5),
    other_files=st.lists(SEGMENT.map(lambda s: f"docs/{s}.rs"), max_size=5),
)
def test_bucket_files_partitions_without_loss_or_overlap(
    root_files: list[str], extra_files: list[str], other_files: list[str]
) -> None:
    """Buckets are disjoint, complete for matches, and exclude the rest."""
    config = detect.DetectionConfig(extra_crate_dirs=("extra",))
    buckets = detect.bucket_files([*root_files, *extra_files, *other_files], config)
    assert sorted(buckets.get(".", [])) == sorted(root_files)
    assert sorted(buckets.get("extra", [])) == sorted(extra_files)
    bucketed = [name for names in buckets.values() for name in names]
    assert len(bucketed) == len(root_files) + len(extra_files)
    assert not (set(buckets.get(".", ())) & set(buckets.get("extra", ())))


@given(
    paths=st.lists(
        st.lists(SEGMENT, min_size=1, max_size=3).map(
            lambda parts: "src/" + "/".join(parts) + ".py"
        ),
        max_size=6,
    )
)
def test_module_globs_are_deduplicated_module_patterns(paths: list[str]) -> None:
    """Globs are unique module patterns with no path or suffix residue."""
    scope = run_mutmut.MutmutScope(source_paths=("src/",))
    globs = run_mutmut.files_to_module_globs(" ".join(paths), "src/", scope)
    # Compare against the expected module path rather than asserting that
    # ".py" is absent: a directory segment may itself be named "py", so
    # "src/a/py.py" correctly yields "a.py.*".
    expected = list(
        dict.fromkeys(
            path.removeprefix("src/").removesuffix(".py").replace("/", ".") + ".*"
            for path in paths
        )
    )
    assert globs == expected, (
        f"module globs must be the deduplicated module patterns {expected}; "
        f"got {globs} for {paths}"
    )
    assert len(globs) == len(set(globs))
    for glob in globs:
        assert glob.endswith(".*")
        assert "/" not in glob
    assert len(globs) <= len(paths)


@given(paths=st.lists(TEST_LIKE_FILE, max_size=8))
def test_configured_source_scope_keeps_test_like_modules(paths: list[str]) -> None:
    """Caller source paths, not test-like names, decide mutability."""
    scope = run_mutmut.MutmutScope(source_paths=("src/",))
    globs = run_mutmut.files_to_module_globs(" ".join(paths), "src/", scope)
    expected = list(
        dict.fromkeys(
            path.removeprefix("src/").removesuffix(".py").replace("/", ".") + ".*"
            for path in paths
        )
    )
    assert globs == expected, (
        f"configured source paths must retain test-like modules: {paths}"
    )


@given(paths=st.lists(TEST_ONLY_FILE, min_size=1, max_size=8))
def test_test_only_paths_outside_source_scope_produce_no_globs(
    paths: list[str],
) -> None:
    """Conventional test files outside mutmut's source root are not mutated."""
    scope = run_mutmut.MutmutScope(source_paths=("src/",))
    assert run_mutmut.files_to_module_globs(" ".join(paths), "src/", scope) == [], (
        f"test-only paths outside source_paths must produce no globs: {paths}"
    )


_NON_TEST_SEGMENT = SEGMENT.filter(lambda value: value not in {"test", "tests"})
_MUTABLE_MODULE_NAME = SEGMENT.filter(
    lambda value: (
        value != "conftest"
        and not value.startswith("test_")
        and not value.endswith("_test")
    )
)


def _scope_paths(package: str, sibling: str, child: str, module: str) -> list[str]:
    """Build changed paths that share generated directory prefixes."""
    return [
        f"src/{package}/{child}/{module}.py",
        f"src/{sibling}/{module}.py",
        f"vendor/{module}.py",
    ]


def _draw_scope_filters(
    draw: st.DrawFn,
    package: str,
    sibling: str,
    child: str,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Draw overlapping source, inclusion, and exclusion filters."""
    source_paths = draw(
        st.sampled_from(
            [
                ("src/", f"src/{package}/"),
                ("src/", f"src/{sibling}/"),
                ("src/", "vendor/"),
            ]
        )
    )
    only_mutate = draw(
        st.sampled_from(
            [
                ("src/", f"src/{package}/"),
                (f"src/{sibling}/",),
                ("src/", f"src/{sibling}/"),
                ("vendor/",),
            ]
        )
    )
    exclusions = draw(
        st.lists(
            st.sampled_from(
                [
                    f"src/{package}/",
                    f"src/{package}/{child}/",
                    f"src/{sibling}/",
                    "vendor/",
                ]
            ),
            max_size=4,
            unique=True,
        )
    )
    return source_paths, only_mutate, tuple(exclusions)


def _matches_scope_oracle(path: str, scope: run_mutmut.MutmutScope) -> bool:
    """Return whether the oracle considers ``path`` a mutable source."""
    if not any(_matches_prefix_oracle(path, p) for p in scope.source_paths):
        return False
    if not any(_matches_prefix_oracle(path, p) for p in scope.only_mutate):
        return False
    return not any(_matches_prefix_oracle(path, p) for p in scope.do_not_mutate)


def _expected_scope_globs(paths: list[str], scope: run_mutmut.MutmutScope) -> list[str]:
    """Compute the module globs an independent prefix oracle expects."""
    return [
        path.removeprefix("src/").removesuffix(".py").replace("/", ".") + ".*"
        for path in paths
        if _matches_scope_oracle(path, scope)
    ]


@st.composite
def _scope_filter_cases(
    draw: st.DrawFn,
) -> tuple[list[str], run_mutmut.MutmutScope, list[str]]:
    """Generate changed paths and overlapping mutmut scope prefixes."""
    package = draw(_NON_TEST_SEGMENT)
    sibling = draw(_NON_TEST_SEGMENT.filter(lambda value: value != package))
    child = draw(_NON_TEST_SEGMENT)
    module = draw(_MUTABLE_MODULE_NAME)
    paths = _scope_paths(package, sibling, child, module)
    source_paths, only_mutate, exclusions = _draw_scope_filters(
        draw, package, sibling, child
    )
    scope = run_mutmut.MutmutScope(
        source_paths=source_paths,
        only_mutate=only_mutate,
        do_not_mutate=exclusions,
    )
    return paths, scope, _expected_scope_globs(paths, scope)


def _matches_prefix_oracle(path: str, pattern: str) -> bool:
    """Match paths against literal directory-prefix patterns for the oracle."""
    directory = pattern.rstrip("/")
    return path == directory or path.startswith(f"{directory}/")


@given(case=_scope_filter_cases())
def test_scope_filters_match_independent_prefix_oracle(
    case: tuple[list[str], run_mutmut.MutmutScope, list[str]],
) -> None:
    """Overlapping source, inclusion and exclusion prefixes filter paths."""
    paths, scope, expected = case
    actual = run_mutmut.files_to_module_globs(" ".join(paths), "src/", scope)
    assert actual == expected, (
        f"configured overlapping prefixes should produce {expected} for {paths}; "
        f"got {actual} using {scope}"
    )


@given(
    suffixes=st.lists(INPUT_SUFFIX, max_size=8),
    other_names=st.lists(OTHER_ENV_NAME, max_size=8),
)
def test_mutation_child_environment_removes_only_input_variables(
    suffixes: list[str], other_names: list[str]
) -> None:
    """The child copy drops workflow inputs and preserves other variables."""
    input_names = [f"INPUT_{suffix}" for suffix in suffixes]
    environ = dict.fromkeys([*input_names, *other_names], "value")

    child_env = run_mutmut._mutation_child_environment(environ)

    assert set(child_env) == set(other_names), (
        "the child environment must preserve every non-INPUT_ variable"
    )
    assert environ.keys() == set(input_names) | set(other_names), (
        "filtering the child environment must not mutate the caller's mapping"
    )


@given(
    entries=st.lists(
        st.tuples(
            st.lists(SEGMENT, min_size=1, max_size=3), st.integers(0, 99), STATUS
        ),
        max_size=8,
    )
)
def test_parse_results_round_trips_rendered_lines(
    entries: list[tuple[list[str], int, str]],
) -> None:
    """Rendered result lines parse back to the same names and statuses."""
    expected: list[run_mutmut.MutantResult] = []
    lines = ["warning: some noise", ""]
    for parts, index, status in entries:
        name = ".".join([*parts, f"x_f__mutmut_{index}"])
        expected.append(run_mutmut.MutantResult(name=name, status=status))
        lines.append(f"    {name}: {status}")
    parsed = run_mutmut.parse_results("\n".join(lines))
    assert parsed == expected


@given(summaries=st.lists(COUNTED, max_size=20))
def test_parse_outcomes_counts_match_entries(summaries: list[str]) -> None:
    """Counts sum to the entry total; survivors equal the missed count."""
    payload: dict[str, object] = {
        "outcomes": [
            {"scenario": "Baseline", "summary": "Success"},
            *(
                {
                    "scenario": {"Mutant": {"file": "f.rs", "name": "m"}},
                    "summary": summary,
                }
                for summary in summaries
            ),
        ]
    }
    counts, survivors = summarize.parse_outcomes(payload)
    assert sum(counts.values()) == len(summaries)
    assert len(survivors) == counts["MissedMutant"]
    assert counts["MissedMutant"] == summaries.count("MissedMutant")


@given(
    files=st.lists(SEGMENT.map(lambda s: f"extra/src/{s}.rs"), min_size=1, max_size=5)
)
def test_scoped_matrix_strips_target_dir_prefix(files: list[str]) -> None:
    """Scoped entries carry paths relative to their target directory."""
    entries = detect.scoped_run_matrix({"extra": files})
    assert len(entries) == 1
    for relative in entries[0].files.split():
        assert not relative.startswith("extra/")
        assert relative.startswith("src/")


@given(
    max_bytes=st.integers(min_value=1, max_value=4096),
    stdout_chunks=st.lists(st.binary(max_size=1024), max_size=20),
    stderr_chunks=st.lists(st.binary(max_size=1024), max_size=20),
)
def test_capture_retains_independent_bounded_stream_prefixes(
    max_bytes: int,
    stdout_chunks: list[bytes],
    stderr_chunks: list[bytes],
) -> None:
    """Each stream keeps its own prefix with exact byte accounting."""
    streams = {name: io.BytesIO() for name in ("stdout", "stderr")}
    evidence = mutation_capture._CaptureEvidence(max_bytes, streams)

    for chunk in stdout_chunks:
        evidence._record_chunk("stdout", chunk)
    for chunk in stderr_chunks:
        evidence._record_chunk("stderr", chunk)

    for name, chunks in (("stdout", stdout_chunks), ("stderr", stderr_chunks)):
        expected = b"".join(chunks)
        assert streams[name].getvalue() == expected[:max_bytes]
        assert evidence.counts[name]["bytes_seen"] == len(expected)
        assert evidence.counts[name]["bytes_saved"] == min(len(expected), max_bytes)
        assert evidence.counts[name]["truncated_bytes"] == max(
            0, len(expected) - max_bytes
        )
