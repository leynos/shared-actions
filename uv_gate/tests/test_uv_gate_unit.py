"""Unit tests for the pure parts of ``uv_gate``: classification, pins, cleaning."""

from __future__ import annotations

import os
import pathlib
import stat
import subprocess  # exceptions only; nothing is run
import sys
import threading
import time
import types
import typing as typ

import pytest
from _harness import fixture_text, other_device_dir
from hypothesis import example, given
from hypothesis import strategies as st

import uv_gate

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

SEP = os.pathsep


@pytest.mark.parametrize(
    ("fixture", "kind"),
    [
        ("cache_miss", uv_gate.Kind.CACHE_MISS),
        ("stale_offline_ambiguous", uv_gate.Kind.OFFLINE_RESOLUTION),
        ("offline_registry_download", uv_gate.Kind.OFFLINE_RESOLUTION),
        ("offline_tool_resolve", uv_gate.Kind.OFFLINE_RESOLUTION),
        ("stale_lock_online", uv_gate.Kind.STALE_LOCK),
        ("missing_lock", uv_gate.Kind.MISSING_LOCK),
        ("missing_package", uv_gate.Kind.MISSING_PACKAGE),
        ("missing_revision", uv_gate.Kind.MISSING_REVISION),
        ("auth_missing_repo", uv_gate.Kind.AUTH),
        ("missing_python", uv_gate.Kind.MISSING_PYTHON),
        ("missing_git_source", uv_gate.Kind.MISSING_GIT_SOURCE),
    ],
)
def test_classify_recognises_recorded_uv_output(
    fixture: str, kind: uv_gate.Kind
) -> None:
    """Each class is recognized from output recorded from uv 0.9.21."""
    assert uv_gate.classify(fixture_text(fixture)) is kind


def test_classify_tolerates_wrapped_messages() -> None:
    """Match a signature that spans lines, since uv wraps at the terminal width."""
    wrapped = (
        "Network connectivity is disabled, but\n      the   requested data\n"
        "  wasn't found in the cache for: `https://example.invalid/x.whl`"
    )
    assert uv_gate.classify(wrapped) is uv_gate.Kind.CACHE_MISS


@pytest.mark.parametrize(
    "text",
    [
        "",
        "AssertionError: 1 != 2",
        "error: Failed to spawn: `pytest`",
        "Network connectivity is disabled",
    ],
)
def test_classify_returns_unknown_for_everything_else(text: str) -> None:
    """Text that is not a recognized uv failure never triggers a retry path."""
    assert uv_gate.classify(text) is uv_gate.Kind.UNKNOWN


@pytest.mark.parametrize(
    "spec",
    [
        "ruff==0.16.4",
        "ty==0.0.1a20",
        "typos@1.2.3",
        "pkg[extra]==2.0",
        "git+https://github.com/leynos/tool.git@" + "a" * 40,
        "git+https://github.com/leynos/tool@" + "0123456789abcdef" * 2 + "01234567",
        # An `@` in the fragment does not hide the pinned ref before it.
        "git+https://github.com/leynos/tool.git@" + "a" * 40 + "#subdirectory=a@b",
    ],
)
def test_is_pinned_accepts_exact_pins(spec: str) -> None:
    """Exact versions and full commit SHAs are accepted."""
    assert uv_gate.is_pinned(spec)


@pytest.mark.parametrize(
    "spec",
    [
        "ruff",
        "ruff>=0.16",
        "ruff~=0.16.0",
        "ruff==",
        "typos@latest",
        "typos@",
        "==1.2.3",
        "@1.2.3",
        "-ruff==0.16.4",
        "ru ff==0.16.4",
        "git+https://github.com/leynos/tool.git@v0.1.3",
        "git+https://github.com/leynos/tool.git@" + "a" * 39,
        "git+https://github.com/leynos/tool.git",
        # A 40-digit value after an `@` in the fragment is not the Git ref.
        "git+https://github.com/leynos/tool.git#subdirectory=a@" + "a" * 40,
        "git+ssh://git@github.com/leynos/tool.git",
        "",
    ],
)
def test_is_pinned_rejects_everything_else(spec: str) -> None:
    """Bare names, ranges, tags, branches and short SHAs are not pins."""
    assert not uv_gate.is_pinned(spec)


def test_clean_environment_drops_inherited_state(tmp_path: Path) -> None:
    """Tokens, Git configuration, BASH_ENV and uv locations are removed."""
    lody = tmp_path / ".lody"
    environ = {
        "GH_TOKEN": "x",
        "GITHUB_TOKEN": "y",
        "BASH_ENV": "/tmp/rc",  # noqa: S108  # value is never used
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "k",
        "UV_CACHE_DIR": ".uv-cache",
        "UV_TOOL_DIR": ".uv-tools",
        "KEEP": "me",
        "PATH": SEP.join(["/usr/bin", str(lody), str(lody / "bin"), "/bin"]),
    }
    env = uv_gate.clean_environment(environ, tmp_path)
    assert env == {
        "KEEP": "me",
        "PATH": SEP.join(["/usr/bin", "/bin"]),
        "GIT_TERMINAL_PROMPT": "0",
    }
    assert "GH_TOKEN" in environ, "the input mapping is not modified"


def test_clean_environment_keeps_lookalike_path_entries(tmp_path: Path) -> None:
    """Only ``~/.lody`` and its children go; a sibling with the prefix stays."""
    lookalike = str(tmp_path / ".lody-tools")
    env = uv_gate.clean_environment({"PATH": lookalike}, tmp_path)
    assert env["PATH"] == lookalike


def test_needs_copy_mode_false_on_one_device(tmp_path: Path) -> None:
    """A cache and a repository on one filesystem link rather than copy."""
    cache = tmp_path / "cache"
    cache.mkdir()
    assert not uv_gate.copy_mode_required(cache, tmp_path / ".venv", tmp_path)


def test_needs_copy_mode_true_across_devices(tmp_path: Path) -> None:
    """A cache on another filesystem forces copy mode."""
    other = other_device_dir(tmp_path)
    if other is None:
        pytest.skip("no second filesystem available")
    cache = other / "uv-gate-unit-cache"
    cache.mkdir(exist_ok=True)
    try:
        assert uv_gate.copy_mode_required(cache, tmp_path / ".venv", tmp_path)
    finally:
        cache.rmdir()


def test_needs_copy_mode_follows_a_symlinked_environment(tmp_path: Path) -> None:
    """The environment's own device counts, even when ``.venv`` is a symlink."""
    other = other_device_dir(tmp_path)
    if other is None:
        pytest.skip("no second filesystem available")
    target = other / "uv-gate-unit-venv"
    target.mkdir(exist_ok=True)
    cache = tmp_path / "cache"
    cache.mkdir()
    (tmp_path / ".venv").symlink_to(target)
    try:
        assert uv_gate.copy_mode_required(cache, tmp_path / ".venv", tmp_path)
    finally:
        (tmp_path / ".venv").unlink()
        target.rmdir()


def test_tool_spec_prefers_from_over_the_command() -> None:
    """``--from`` names the package, in either spelling."""
    assert uv_gate.tool_spec(["--from", "ruff==1"], ["ruff"]) == "ruff==1"
    assert uv_gate.tool_spec(["--from=ruff==1"], ["ruff"]) == "ruff==1"
    assert uv_gate.tool_spec([], ["typos@1.2.3", "--version"]) == "typos@1.2.3"


def test_tool_spec_needs_something_to_run() -> None:
    """No ``--from`` and no command is a refusal."""
    with pytest.raises(uv_gate.GateError):
        uv_gate.tool_spec([], [])


class FakeDevices:
    """Return scripted device numbers and record which paths were asked about."""

    def __init__(self, devices: dict[Path, int], default: int = 1) -> None:
        """Map resolved paths to device numbers; others get ``default``."""
        self.devices = {path.resolve(): number for path, number in devices.items()}
        self.default = default
        self.asked: list[Path] = []

    def __call__(self, path: Path) -> int:
        """Record ``path`` and return its scripted device."""
        self.asked.append(path)
        return self.devices.get(path, self.default)


def test_copy_mode_when_the_devices_differ(tmp_path: Path) -> None:
    """Different device numbers select copy mode, without a second filesystem."""
    cache = tmp_path / "cache"
    cache.mkdir()
    devices = FakeDevices({cache: 2})
    assert uv_gate.copy_mode_required(cache, tmp_path / ".venv", tmp_path, devices)


def test_no_copy_mode_when_the_devices_match(tmp_path: Path) -> None:
    """The same device number leaves uv to link, without a second filesystem."""
    cache = tmp_path / "cache"
    cache.mkdir()
    devices = FakeDevices({cache: 7, tmp_path: 7})
    assert not uv_gate.copy_mode_required(cache, tmp_path / ".venv", tmp_path, devices)


def test_device_check_uses_the_repository_when_there_is_no_environment(
    tmp_path: Path,
) -> None:
    """A project environment that does not exist yet falls back to the repo."""
    cache = tmp_path / "cache"
    cache.mkdir()
    devices = FakeDevices({tmp_path: 3, cache: 3})
    assert not uv_gate.copy_mode_required(cache, tmp_path / ".venv", tmp_path, devices)
    assert devices.asked == [tmp_path.resolve(), cache.resolve()]


def test_device_check_uses_the_existing_environment(tmp_path: Path) -> None:
    """An existing environment, not the repository, is compared with the cache."""
    cache = tmp_path / "cache"
    cache.mkdir()
    environment = tmp_path / ".venv"
    environment.mkdir()
    devices = FakeDevices({environment: 5, cache: 5, tmp_path: 9})
    assert not uv_gate.copy_mode_required(cache, environment, tmp_path, devices)
    assert devices.asked[0] == environment.resolve()


def test_device_check_resolves_a_symlinked_environment(tmp_path: Path) -> None:
    """A ``.venv`` symlinked elsewhere is judged by where it really lives."""
    cache = tmp_path / "cache"
    cache.mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    environment = tmp_path / ".venv"
    try:
        environment.symlink_to(target, target_is_directory=True)
    except OSError:  # pragma: no cover - symlinks need privilege on Windows
        pytest.skip("symlinks are not permitted here")
    devices = FakeDevices({target: 2, cache: 1, tmp_path: 1})
    assert uv_gate.copy_mode_required(cache, environment, tmp_path, devices)
    assert target.resolve() in devices.asked


def test_device_check_resolves_a_symlinked_cache(tmp_path: Path) -> None:
    """A cache reached through a symlink is judged by its real location."""
    real = tmp_path / "real-cache"
    real.mkdir()
    link = tmp_path / "cache-link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:  # pragma: no cover - symlinks need privilege on Windows
        pytest.skip("symlinks are not permitted here")
    devices = FakeDevices({real: 4, tmp_path: 1})
    assert uv_gate.copy_mode_required(link, tmp_path / ".venv", tmp_path, devices)
    assert real.resolve() in devices.asked


@pytest.mark.parametrize(
    "variable",
    [
        "UV_OFFLINE",
        "UV_NO_CACHE",
        "UV_FROZEN",
        "UV_LOCKED",
        "UV_REFRESH",
        "UV_REFRESH_PACKAGE",
        "UV_UPGRADE",
    ],
)
def test_clean_environment_drops_policy_overrides(
    tmp_path: Path, variable: str
) -> None:
    """Inherited uv switches that override the gate's policy are removed."""
    env = uv_gate.clean_environment({variable: "1", "PATH": "/usr/bin"}, tmp_path)
    assert variable not in env


@pytest.mark.parametrize(
    "flag",
    [
        "--refresh",
        "--refresh-package",
        "--refresh-package=x",
        "--upgrade-package=x",
        "--reinstall-package",
        "-U",
        "-P",
        "-Pruff",
        "-n",
        "-qU",
        "-vn",
        "-qn",
        "-qPruff",
        "-vvU",
        "-Pruff==1.0",
        "-n4",
    ],
)
def test_refuse_forbidden_covers_the_families(flag: str) -> None:
    """Whole flag families and the short aliases are refused."""
    with pytest.raises(uv_gate.GateError):
        uv_gate._refuse_forbidden(["--group", "dev", flag])


@pytest.mark.parametrize(
    "flag", ["--group", "--python=3.12", "-p", "-q", "-qv", "-p3.12", "--extra"]
)
def test_refuse_forbidden_leaves_ordinary_flags_alone(flag: str) -> None:
    """Ordinary options are not caught by the families or the aliases."""
    uv_gate._refuse_forbidden([flag, "dev"])


@pytest.mark.parametrize(
    ("spec", "described"),
    [
        ("git+https://user:secret@host/x.git@v1", "a git+ URL"),
        ("ruff>=0.16", "ruff"),
        ("typos@latest", "typos"),
        ("==1", "an unnamed tool"),
    ],
)
def test_describe_spec_names_the_tool_only(spec: str, described: str) -> None:
    """Logs carry the package name, never a URL or its credentials."""
    assert uv_gate.describe_spec(spec) == described


NAMES = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}", fullmatch=True)
VERSIONS = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._+!-]{0,20}", fullmatch=True).filter(
    lambda v: v != "latest"
)
EXTRAS = st.one_of(st.just(""), st.from_regex(r"\[[a-z0-9,]{1,8}\]", fullmatch=True))
SHAS = st.from_regex(r"[0-9a-f]{40}", fullmatch=True)


@given(NAMES, EXTRAS, VERSIONS, st.sampled_from(["==", "@"]))
def test_every_well_formed_exact_pin_is_accepted(
    name: str, extras: str, version: str, separator: str
) -> None:
    """Any valid name, optional extras, separator and version is a pin."""
    assert uv_gate.is_pinned(f"{name}{extras}{separator}{version}")


@given(SHAS)
def test_every_full_lowercase_sha_is_a_pin(sha: str) -> None:
    """A 40-digit lower-case SHA pins a git URL, with or without a fragment."""
    assert uv_gate.is_pinned(f"git+https://example.invalid/o/r.git@{sha}")
    assert uv_gate.is_pinned(
        f"git+https://example.invalid/o/r.git@{sha}#subdirectory=x"
    )


@given(NAMES, st.sampled_from([">=", "<=", "~=", ">", "<", "!="]), VERSIONS)
def test_ranges_are_never_pins(name: str, operator: str, version: str) -> None:
    """Range specifiers are not exact pins."""
    assert not uv_gate.is_pinned(f"{name}{operator}{version}")


@given(
    st.from_regex(r"[0-9a-f]{0,39}|[0-9A-F]{40}|[0-9a-f]{41}", fullmatch=True).filter(
        lambda sha: not (len(sha) == 40 and sha == sha.lower())
    )
)
def test_short_long_or_upper_case_shas_are_not_pins(sha: str) -> None:
    """Only a full 40-digit lower-case SHA pins a Git reference."""
    assert not uv_gate.is_pinned(f"git+https://example.invalid/o/r.git@{sha}")


@given(NAMES, st.sampled_from(["==", "@"]))
def test_latest_and_empty_versions_are_never_pins(name: str, separator: str) -> None:
    """``latest`` and an empty version are not exact versions."""
    assert not uv_gate.is_pinned(f"{name}{separator}latest")
    assert not uv_gate.is_pinned(f"{name}{separator}")


def test_validate_request_is_pure_and_accepts_good_requests() -> None:
    """Good requests pass without any environment or filesystem access."""
    uv_gate.validate_request("prepare", ["--group", "dev"])
    uv_gate.validate_request("run", ["--group", "dev", "--", "pytest"])
    uv_gate.validate_request("tool", ["--from", "ruff==1", "--", "ruff"])


@pytest.mark.parametrize(
    ("subcommand", "rest"),
    [
        ("prepare", ["-U"]),
        ("run", []),
        ("run", ["--refresh-package", "x", "--", "pytest"]),
        ("tool", ["--", "ruff"]),
        ("tool", ["-n", "--from", "ruff==1", "--", "ruff"]),
    ],
)
def test_validate_request_refuses_bad_requests(
    subcommand: str, rest: list[str]
) -> None:
    """Forbidden flags, missing commands and unpinned tools are all refused."""
    with pytest.raises(uv_gate.GateError):
        uv_gate.validate_request(subcommand, rest)


def test_flags_after_the_separator_belong_to_the_command() -> None:
    """Only options before ``--`` are uv's; the command's own flags are free."""
    uv_gate.validate_request("run", ["--", "pytest", "--upgrade", "-U", "-n", "4"])


def test_prepare_checks_every_argument_it_forwards() -> None:
    """`prepare` forwards everything to uv sync, so nothing escapes the check."""
    with pytest.raises(uv_gate.GateError):
        uv_gate.validate_request("prepare", ["--", "--upgrade"])


def test_needs_copy_mode_is_a_pure_comparison_of_two_devices(tmp_path: Path) -> None:
    """Given resolved paths, only the injected device function is consulted."""
    first, second = tmp_path / "a", tmp_path / "b"
    assert uv_gate.needs_copy_mode(first, second, FakeDevices({first: 1, second: 2}))
    assert not uv_gate.needs_copy_mode(
        first, second, FakeDevices({first: 4, second: 4})
    )


def test_needs_copy_mode_never_touches_the_filesystem() -> None:
    """Paths that do not exist are fine: nothing but ``device`` is called."""
    seen: list[pathlib.Path] = []

    def device(path: pathlib.Path) -> int:
        """Record ``path`` and return device 1."""
        seen.append(path)
        return 1

    missing = pathlib.Path("/nonexistent/uv-gate/a")
    other = pathlib.Path("/nonexistent/uv-gate/b")
    assert not uv_gate.needs_copy_mode(missing, other, device)
    assert seen == [missing, other]


def test_probe_link_paths_turns_an_oserror_into_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path that cannot be inspected is a GateError, not a traceback."""

    def fail(_self: Path) -> bool:
        """Raise PermissionError to simulate an uninspectable path."""
        message = "denied"
        raise PermissionError(message)

    monkeypatch.setattr(type(tmp_path), "exists", fail)
    with pytest.raises(uv_gate.GateError, match="cannot resolve"):
        uv_gate.probe_link_paths(tmp_path / "cache", tmp_path / ".venv", tmp_path)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "the fake uv is a #! script, which Windows cannot execute; the timeout path "
        "is plain Popen.communicate(timeout=) and kill(), with no platform branch"
    ),
)
def test_a_stalled_cache_query_is_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A uv that never answers `cache dir` ends in a GateError, not a hang."""
    fake = tmp_path / "uv"
    fake.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(uv_gate, "CACHE_QUERY_SECONDS", 0.3)
    with pytest.raises(uv_gate.GateError, match="did not answer"):
        uv_gate._query_cache_dir(str(fake), {"PATH": "/usr/bin:/bin"})


def test_a_failing_git_shim_is_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the shim directory cannot be made, the context is refused and closed."""

    def fail(*_args: object, **_kwargs: object) -> str:
        """Raise OSError to simulate a shim directory that cannot be created."""
        message = "no space"
        raise OSError(message)

    monkeypatch.setattr(uv_gate.tempfile, "mkdtemp", fail)
    context = uv_gate.Context({"PATH": "/usr/bin"}, "uv", tmp_path)
    if not (uv_gate.SYSTEM_GIT.is_file() and os.access(uv_gate.SYSTEM_GIT, os.X_OK)):
        pytest.skip("no system git to shim")
    with pytest.raises(uv_gate.GateError, match="Git shim"):
        uv_gate._with_git_shim(context)


def test_a_shim_that_fails_after_its_directory_exists_is_cleaned_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the symlink cannot be made, the half-built shim directory is removed."""
    if not (uv_gate.SYSTEM_GIT.is_file() and os.access(uv_gate.SYSTEM_GIT, os.X_OK)):
        pytest.skip("no system git to shim")
    made = tmp_path / "shim"
    made.mkdir()
    monkeypatch.setattr(uv_gate.tempfile, "mkdtemp", lambda **_kw: str(made))

    def fail(_self: Path, _target: object) -> None:
        """Raise OSError to simulate a symlink that cannot be created."""
        message = "no symlinks"
        raise OSError(message)

    monkeypatch.setattr(type(tmp_path), "symlink_to", fail)
    context = uv_gate.Context({"PATH": "/usr/bin"}, "uv", tmp_path)
    with pytest.raises(uv_gate.GateError, match="Git shim"):
        uv_gate._with_git_shim(context)
    assert not made.exists()


@pytest.mark.parametrize(
    "fixture",
    [
        "missing_python_near_miss",
        "no_interpreter_elsewhere",
        "download_hint_only",
        "git_operation_failed_no_reason",
        "git_fetches_forbidden_elsewhere",
    ],
)
def test_near_misses_for_a_missing_interpreter_stay_unknown(fixture: str) -> None:
    """The header alone, or another search location, does not prove a download."""
    assert uv_gate.classify(fixture_text(fixture)) is uv_gate.Kind.UNKNOWN


def test_only_the_online_recoverable_classes_earn_a_retry() -> None:
    """The set is exactly the proven misses; a new class must be added here."""
    expected = {
        uv_gate.Kind.CACHE_MISS,
        uv_gate.Kind.OFFLINE_RESOLUTION,
        uv_gate.Kind.MISSING_PYTHON,
        uv_gate.Kind.MISSING_GIT_SOURCE,
    }
    assert expected == uv_gate.ONLINE_RECOVERABLE


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_the_version_is_reported(flag: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Either switch prints exactly the helper's version, nothing else, and exits 0."""
    assert uv_gate.main([flag]) == 0
    captured = capsys.readouterr()
    assert captured.out == "uv_gate 0.2.6\n", captured.out
    assert captured.err == ""
    assert uv_gate.VERSION == "0.2.6", uv_gate.VERSION


SHA = "0123456789abcdef0123456789abcdef01234567"
URL = "git+https://example.invalid/org/tool.git"


@pytest.mark.parametrize(
    "spec",
    [
        f"tool[extra] @ {URL}@{SHA}",
        f"tool[a,b] @ {URL}@{SHA}",
        f"tool[extra]@{URL}@{SHA}",
        f"tool[extra]   @   {URL}@{SHA}",
        f"tool[extra] @ {URL}@{SHA}#subdirectory=packages/x",
        f"tool @ {URL}@{SHA}",
    ],
)
def test_is_pinned_accepts_a_direct_reference_at_a_full_commit(spec: str) -> None:
    """`pkg[extra] @ git+URL@<40-hex>` is a pin, with or without a fragment."""
    assert uv_gate.is_pinned(spec)


@pytest.mark.parametrize(
    "spec",
    [
        f"tool[extra] @ {URL}@main",
        f"tool[extra] @ {URL}@v1.2.3",
        f"tool[extra] @ {URL}@{SHA[:12]}",
        f"tool[extra] @ {URL}@{SHA}0",
        f"tool[extra] @ {URL}",
        f"tool[extra] @ {URL}#subdirectory=a@{SHA}",
        "tool[extra] @ https://example.invalid/tool-1.0.tar.gz",
        f"tool[extra] @ {URL}@{SHA.upper()}",
        f"[extra] @ {URL}@{SHA}",
        f" @ {URL}@{SHA}",
    ],
)
def test_is_pinned_rejects_a_direct_reference_that_is_not_a_full_commit(
    spec: str,
) -> None:
    """A branch, a tag, a short or long SHA, no ref, or a non-Git URL is no pin."""
    assert not uv_gate.is_pinned(spec)


@pytest.mark.parametrize(
    "spec",
    [
        f"git+https://example.invalid/o/r.git?x=@{SHA}",
        f"git+https://example.invalid/o/r.git?ref=main&x=@{SHA}#egg=r",
        f"tool[extra] @ git+https://example.invalid/o/r.git?x=@{SHA}",
    ],
)
def test_is_pinned_ignores_a_revision_that_sits_in_the_query_string(spec: str) -> None:
    """An `@<sha>` after `?` is not the ref the URL names, so it is no pin."""
    assert not uv_gate.is_pinned(spec)


def test_is_pinned_reads_the_revision_before_a_query_string() -> None:
    """The path's own revision still pins when a query string follows it."""
    assert uv_gate.is_pinned(f"git+https://example.invalid/o/r.git@{SHA}?x=1")


def test_a_cache_answer_without_colour_is_what_the_gate_uses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escape codes around uv's answer are stripped; a relative one is refused."""
    cache = tmp_path / "cache"
    answers = iter([f"\x1b[36m{cache}\x1b[0m\n", "relative/cache\n"])

    done = types.SimpleNamespace(
        returncode=0, communicate=lambda timeout: (next(answers), "")
    )

    monkeypatch.setattr(uv_gate.subprocess, "Popen", lambda *_a, **_k: done)
    assert uv_gate._cache_location({}, "uv", {}) == cache
    with pytest.raises(uv_gate.GateError, match="not an absolute path"):
        uv_gate._cache_location({}, "uv", {})


def test_a_url_that_cannot_be_parsed_is_not_a_pin_and_leaks_nothing() -> None:
    """A parse failure reads as unpinned and raises nothing that holds a credential."""
    spec = "git+https://user:secret@example.invalid\uff1a443/repo.git@" + SHA
    assert not uv_gate.is_pinned(spec)


def test_cache_resolution_does_not_create_directories(tmp_path: Path) -> None:
    """Selecting a path has no filesystem effects until creation is requested."""
    cache = tmp_path / "global"
    ci = {"GITHUB_ACTIONS": "true", "UV_CACHE_DIR": str(cache)}
    assert uv_gate._cache_location(ci, "uv", {}) == cache, uv_gate._cache_location(
        ci, "uv", {}
    )
    assert not cache.exists(), "asking for the location created it"
    uv_gate._ensure_cache(cache)
    assert cache.is_dir(), "the cache was not created"


@pytest.mark.parametrize(
    "flag",
    [
        "--no-cache-dir",
        "--no-cache-dir=true",
        "--cache-dir",
        "--cache-dir=.uv-cache",
        "--force-reinstall",
    ],
)
def test_refuse_cache_alias(flag: str) -> None:
    """A cache location, or an alias of a refused flag, must not get through."""
    with pytest.raises(uv_gate.GateError, match="not allowed"):
        uv_gate.validate_request("prepare", [flag])


def test_clean_environment_drops_lody_spelt_another_way(tmp_path: Path) -> None:
    """An unnormalized entry under ``~/.lody`` is still dropped from ``PATH``."""
    spelt = f"{tmp_path}{os.sep}.{os.sep}.lody{os.sep}bin"
    env = uv_gate.clean_environment(
        {"PATH": SEP.join(["/usr/bin", spelt, "/bin"])}, tmp_path
    )
    assert env["PATH"].split(SEP) == ["/usr/bin", "/bin"], env["PATH"].split(SEP)


def _raising(error: Exception) -> typ.NoReturn:
    """Raise ``error`` from inside a lambda."""
    raise error


@pytest.mark.parametrize(
    ("answer", "values"),
    [((0, "/a\0/b c\0"), ["/a", "/b c"]), ((1, ""), [])],
)
def test_the_safe_directory_query_returns_the_values(
    capsys: pytest.CaptureFixture[str],
    answer: tuple[int, str],
    values: list[str],
) -> None:
    """Set values come back in order, an unset key as none; nothing is printed."""
    assert uv_gate.safe_directories({}, lambda _: answer) == values, answer
    assert capsys.readouterr() == ("", ""), "the query printed something"


@pytest.mark.parametrize(
    ("run_git", "said"),
    [
        (lambda _: (128, ""), "exited with status 128"),
        (lambda _: _raising(OSError("denied")), "failed: denied"),
        (lambda _: _raising(subprocess.TimeoutExpired("git", 60)), "timed out"),
    ],
)
def test_a_failed_safe_directory_query_raises(
    capsys: pytest.CaptureFixture[str],
    run_git: cabc.Callable[[cabc.Mapping[str, str]], tuple[int, str]],
    said: str,
) -> None:
    """A failed query is told apart from an unset key, and prints nothing."""
    with pytest.raises(uv_gate.GateError, match=said):
        uv_gate.safe_directories({}, run_git)
    assert capsys.readouterr() == ("", ""), "the query printed something"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake git")
def test_a_git_that_hangs_is_stopped(tmp_path: Path) -> None:
    """The default runner kills a silent Git instead of waiting for it."""
    fake = tmp_path / "git"
    fake.write_text("#!/bin/sh\nexec /bin/sleep 30\n", encoding="utf-8")
    fake.chmod(0o755)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        uv_gate._run_git({"PATH": str(tmp_path)}, timeout=0.5)
    assert time.monotonic() - started < 10, "the query was waited for, not stopped"


@given(st.lists(st.text(st.characters(exclude_characters="\0", codec="utf-8"))))
def test_every_trusted_directory_is_carried_over_as_written(
    values: list[str],
) -> None:
    """The count, keys and values describe exactly the list given."""
    env = uv_gate.isolated_git_environment({}, values)
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    assert count == len(values), env
    assert [env[f"GIT_CONFIG_KEY_{n}"] for n in range(count)] == [
        "safe.directory"
    ] * count, env
    assert [env[f"GIT_CONFIG_VALUE_{n}"] for n in range(count)] == values, env
    assert env["GIT_CONFIG_NOSYSTEM"] == "1", env
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull, env


@given(st.lists(st.sampled_from(["", "."]), max_size=4), st.sampled_from(["", "/"]))
def test_no_spelling_of_the_lody_directory_stays_on_path(
    filler: list[str], trailing: str
) -> None:
    """Dot and doubled separators hide nothing, and a sibling is kept."""
    home = "/home/caller"
    spelt = "/".join([home, *filler, ".lody", *filler, "bin"]) + trailing
    sibling = f"{home}/.lody-tools"
    env = uv_gate.clean_environment(
        {"PATH": SEP.join([spelt, sibling])}, pathlib.Path(home)
    )
    assert env["PATH"] == sibling, spelt


@given(st.lists(st.binary(min_size=1, max_size=6000), max_size=6))
@example([b"a" * uv_gate.TAIL_BYTES])
@example([b"a" * uv_gate.TAIL_BYTES, b"b"])
@example([bytes([n]) * 6000 for n in range(40)])
def test_the_stderr_tail_is_the_end_of_the_stream(chunks: list[bytes]) -> None:
    """However the output is split, the tail holds its last bytes and no more."""
    read_end, write_end = os.pipe()
    tail = bytearray()
    exited = threading.Event()
    exited.set()  # nothing is forwarded; only the tail is under test
    stream = os.fdopen(read_end, "rb", buffering=0)
    reader = threading.Thread(target=uv_gate._pump, args=(stream, tail, exited))
    reader.start()
    for chunk in chunks:
        os.write(write_end, chunk)
    os.close(write_end)
    reader.join()
    assert bytes(tail) == b"".join(chunks)[-uv_gate.TAIL_BYTES :], len(tail)


@pytest.mark.parametrize(
    ("args", "spec", "expected"),
    [
        ([], "typos@1.2.3", ["--from", "typos==1.2.3"]),
        ([], "typos==1.2.3", ["--from", "typos==1.2.3"]),
        (["--from", "ruff==1"], "ruff==1", ["--from", "ruff==1"]),
        (["--from=ruff==1"], "ruff==1", ["--from=ruff==1"]),
        ([], "typos@latest", ["--from", "typos@latest"]),
    ],
)
def test_the_probe_is_given_a_requirement(
    args: list[str], spec: str, expected: list[str]
) -> None:
    """Only an exact ``name@version`` command is rewritten for ``--from``."""
    assert uv_gate._probe_options(args, spec) == expected, spec


def _recording_context(
    tmp_path: Path,
    run_git: cabc.Callable[[cabc.Mapping[str, str]], tuple[int, str]],
) -> tuple[uv_gate.Context, Path]:
    """Return a context whose fake uv records the Git settings of each call."""
    seen = tmp_path / "seen"
    fake = tmp_path / "uv"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "${GIT_CONFIG_NOSYSTEM:-0} ${GIT_CONFIG_VALUE_0:-none}" '
        f">> {seen}\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = {"PATH": str(tmp_path)}
    return uv_gate.Context(env, str(fake), tmp_path, run_git), seen


def _prepare(context: uv_gate.Context) -> int:
    """Run ``prepare`` with no options."""
    return uv_gate.prepare(context, [])


def _tool(context: uv_gate.Context) -> int:
    """Run a pinned ``ruff`` through ``tool``."""
    return uv_gate.tool(context, ["--from", "ruff==1"], ["ruff"])


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake uv")
@pytest.mark.parametrize(
    ("command", "fetched"),
    [(_prepare, ["1 /trusted"]), (_tool, ["1 /trusted", "0 none"])],
)
def test_a_fetching_step_carries_what_git_trusts(
    tmp_path: Path,
    command: cabc.Callable[[uv_gate.Context], int],
    fetched: list[str],
) -> None:
    """Each command's fetching step is isolated and keeps the trusted directory."""
    context, seen = _recording_context(tmp_path, lambda _: (0, "/trusted\0"))
    assert command(context) == 0, "the command failed"
    assert seen.read_text(encoding="utf-8").splitlines() == fetched, "wrong settings"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake uv")
@pytest.mark.parametrize(
    "case",
    [(_prepare, ["1 none"]), (_tool, ["1 none", "0 none"])],
)
def test_a_fetching_step_goes_on_when_git_fails(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    case: tuple[cabc.Callable[[uv_gate.Context], int], list[str]],
) -> None:
    """The failure is named once, nothing is carried over and the command runs."""
    command, fetched = case
    context, seen = _recording_context(tmp_path, lambda _: (128, ""))
    assert command(context) == 0, "the command did not go on"
    assert seen.read_text(encoding="utf-8").splitlines() == fetched, "wrong settings"
    said = capfd.readouterr().err
    assert said.count("cannot read safe.directory") == 1, said


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX fake git")
def test_prepare_goes_on_when_git_stalls(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """A silent Git is stopped and named, and the sync still runs, isolated."""
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\nexec /bin/sleep 30\n", encoding="utf-8")
    git.chmod(0o755)
    context, seen = _recording_context(
        tmp_path, lambda env: uv_gate._run_git(env, timeout=0.5)
    )
    started = time.monotonic()
    assert uv_gate.prepare(context, []) == 0, "the sync did not run"
    assert time.monotonic() - started < 10, "the query was waited for, not stopped"
    assert seen.read_text(encoding="utf-8") == "1 none\n", "expected isolation only"
    assert "cannot read safe.directory" in capfd.readouterr().err, "not reported"


def test_a_host_without_git_has_no_trusted_directory(tmp_path: Path) -> None:
    """No Git on ``PATH`` reads as an unset key, not as a failure."""
    assert uv_gate._run_git({"PATH": str(tmp_path)}) == (1, ""), "expected unset"


@pytest.mark.parametrize("spec", ["python@3.13", "pypy@3.11"])
def test_an_interpreter_selector_reaches_the_probe_as_written(spec: str) -> None:
    """``==`` would ask uv for something else than the command does."""
    assert uv_gate._probe_options([], spec) == ["--from", spec], spec


def test_the_reader_owns_its_pipe_until_end_of_file(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """An abandoned reader keeps its descriptor, and forwards nothing more."""
    read_end, write_end = os.pipe()
    stream = os.fdopen(read_end, "rb", buffering=0)
    tail = bytearray()
    exited = threading.Event()
    exited.set()
    reader = threading.Thread(
        target=uv_gate._pump, args=(stream, tail, exited), daemon=True
    )
    reader.start()
    try:
        os.write(write_end, b"late")
        reader.join(0.2)
        assert not stream.closed, "the descriptor was given up while the pipe was open"
    finally:
        os.close(write_end)
    reader.join(5)
    assert stream.closed, "the reader did not close its own pipe"
    assert capfd.readouterr().err == "", "late output was forwarded"
