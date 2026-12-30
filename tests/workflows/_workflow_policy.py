"""Runner-placement and ceiling policy for this repository's workflows.

The labels this repository may name, the exemptions that record a
deliberate exception to a placement rule with its reason, and the jobs
that occupy no runner. Policy only: nothing here reads a file, so a
change of policy never touches the reading boundary in
`_workflow_reading.py`, which re-exports these names for the contracts
that read both. Not a test module, so pytest does not collect it.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

#: The Ubicloud shape every migrated Linux lane starts on. The recipe
#: allows a larger shape only on measured disk or wall-time evidence, and
#: this repository has produced none, so the larger labels are absent
#: from the recognized set below and a move to one would fail here.
UBICLOUD_LINUX: typ.Final[str] = "ubicloud-standard-2"

#: The GitHub-hosted Linux label. Present only where an exemption below
#: says why.
HOSTED_LINUX: typ.Final[str] = "ubuntu-latest"

#: Every runner label this repository is allowed to name, as exact
#: tokens. An unrecognized label fails rather than being classified by
#: the shape of its name, because "starts with ubicloud" would accept a
#: shape nobody measured and "contains ubuntu" would accept
#: `ubicloud-standard-2-ubuntu-2404` as a GitHub-hosted runner.
HOSTED_ARM_LINUX: typ.Final[str] = "ubuntu-24.04-arm"
RECOGNIZED_LINUX_LABELS: typ.Final[frozenset[str]] = frozenset(
    {UBICLOUD_LINUX, HOSTED_LINUX}
)
#: `windows-11-arm` and `ubuntu-24.04-arm` are the GitHub-hosted Arm runners.
#: The Linux Arm one is listed here, not with the Linux labels, because the
#: Ubicloud placement rule is about x86_64 work and no Ubicloud Arm shape has
#: been measured. Listing it here would let any Linux job take it unseen, so
#: `HOSTED_ARM_LINUX_JOBS` names the jobs that may, and a contract enforces it.
#: `ubuntu-24.04` and `ubuntu-22.04` are pinned GitHub-hosted images for the
#: `test-install-nixie.yml` lane, which asserts behaviour that depends on the
#: image's glibc (2.39 and 2.35), so `ubuntu-latest` and Ubicloud's image
#: cannot stand in for them.
RECOGNIZED_OTHER_LABELS: typ.Final[frozenset[str]] = frozenset(
    {
        "macos-15",
        "windows-latest",
        "windows-11-arm",
        "ubuntu-24.04",
        "ubuntu-22.04",
        HOSTED_ARM_LINUX,
    }
)

#: Ubicloud shapes that only the telemetry calibration job names. They are not
#: Linux placement labels: no ordinary lane may use them (the placement rule
#: still demands `UBICLOUD_LINUX` of every other job), and the act vocabulary
#: does not give them an image. They are recognized so the calibration job can
#: be judged at all.
UBICLOUD_CALIBRATION_LABELS: typ.Final[frozenset[str]] = frozenset(
    {"ubicloud-standard-4", "ubicloud-standard-8"}
)

#: Jobs that exist to measure a runner shape, each with the reason. They may
#: name every shape the calibration compares and no other, and their workflow
#: must be dispatch-only because they spend paid minutes.
CALIBRATION_JOBS: typ.Final[cabc.Mapping[tuple[str, str], str]] = {
    ("calibrate-ci-telemetry.yml", "calibrate"): (
        "The job tests whether /proc/stat sampling reports the cores a job "
        "got, which needs one run on each shape the estate right-sizes "
        "between: standard-2, -4 and -8, and GitHub's hosted runner."
    ),
}

_MUTATION_REASON: typ.Final[str] = (
    "Mutation lanes stay GitHub-hosted: they are scheduled, they never "
    "block a developer, and public-repository minutes are free there."
)

_SHORT_SELF_TEST_REASON: typ.Final[str] = (
    "A short self-test that is not a required check and that nothing waits "
    "on, so it takes the free hosted runner rather than a paid one."
)

#: Linux jobs that must stay on a GitHub-hosted runner, each with the
#: reason. A job absent from this mapping must run on Ubicloud.
HOSTED_LINUX_EXEMPTIONS: typ.Final[cabc.Mapping[tuple[str, str], str]] = {
    ("test-fresh-consumer.yml", "fresh-consumer"): (
        "The design runs the fresh-consumer check on free hosted runners, in a "
        "small job of its own that no required check waits on."
    ),
    ("delayed-pr-comment.yml", "delay_and_comment"): (
        "The job sleeps for up to 345 minutes and then posts one comment. "
        "Nothing waits on it, and a paid runner would bill for the sleep."
    ),
    ("coverage-main.yml", "coverage-upload"): (
        "Coverage upload on main blocks no one's work, so it does not need a "
        "paid Ubicloud runner."
    ),
    ("ci.yml", "act-workflows"): (
        "Not a required check and nothing needs it; the lane runs act in "
        "Docker, which a hosted runner provides."
    ),
    (
        "test-export-ubicloud-cache-credentials.yml",
        "refuses-a-github-hosted-runner",
    ): (
        "The job exists to prove the action fails closed against a real "
        "GitHub-hosted cache endpoint. On Ubicloud the endpoint is the one "
        "the action accepts, so the job would pass without testing anything."
    ),
    ("test-install-prover-tools.yml", "installs-and-reverifies"): (
        "A free proof that a real install works and that a poisoned archive "
        "cache is repaired; nothing waits on it, so it needs no paid runner."
    ),
    ("test-install-prover-tools.yml", "refuses-an-unpinned-revision"): (
        "Fails closed before any download; a hosted runner is enough."
    ),
    ("test-install-tool.yml", "installs-sccache-0-12-0"): (
        "A free proof that sccache 0.12.0 really installs, cold then warm, on "
        "each Linux and Windows architecture, including the Arm archives that "
        "only real Arm hardware can prove; nothing waits on it."
    ),
    ("test-setup-rust-sccache.yml", "exports-the-wrapper"): (
        "The job proves setup-rust's GitHub-hosted arm: a local sccache "
        "directory the action caches. On Ubicloud the action selects the "
        "proxy instead, so the job would test the other arm."
    ),
    ("test-setup-rust-sccache.yml", "declines-the-wrapper"): (
        "The job proves export-rustc-wrapper: false end to end and asserts "
        "the hosted arm's local cache location. On Ubicloud the action "
        "selects the proxy instead, so the assertion would test the other "
        "arm."
    ),
    ("test-setup-rust-sccache.yml", "refuses_a_missing_ubicloud_proxy"): (
        "The job proves expect-cache: ubicloud fails closed where there is "
        "no proxy. On Ubicloud the proxy is present and the job would pass "
        "without testing anything."
    ),
    (
        "test-coverage-watchdog.yml",
        "terminates-an-overrunning-cargo",
    ): _SHORT_SELF_TEST_REASON,
    ("test-install-makeutil.yml", "install-makeutil"): _SHORT_SELF_TEST_REASON,
    (
        "test-install-makeutil.yml",
        "install-makeutil-cache-restore",
    ): _SHORT_SELF_TEST_REASON,
    (
        "test-install-makeutil.yml",
        "install-makeutil-digest-mismatch",
    ): _SHORT_SELF_TEST_REASON,
    (
        "test-install-makeutil.yml",
        "install-makeutil-unknown-version",
    ): _SHORT_SELF_TEST_REASON,
    ("test-install-mdtablefix.yml", "install-mdtablefix"): _SHORT_SELF_TEST_REASON,
    ("test-install-whitaker.yml", "install-whitaker"): _SHORT_SELF_TEST_REASON,
    ("test-install-whitaker.yml", "install-whitaker-default"): _SHORT_SELF_TEST_REASON,
    ("test-install-whitaker.yml", "install-whitaker-failure"): _SHORT_SELF_TEST_REASON,
    ("test-setup-rust-clang-lld.yml", "installs-on-linux"): _SHORT_SELF_TEST_REASON,
    ("test-setup-rust-mold.yml", "installs-on-linux"): _SHORT_SELF_TEST_REASON,
    (
        "test-upload-codescene-coverage.yml",
        "cold-runner-contract",
    ): _SHORT_SELF_TEST_REASON,
    ("mutation-cargo.yml", "detect"): _MUTATION_REASON,
    ("mutation-cargo.yml", "mutants"): _MUTATION_REASON,
    ("mutation-cargo.yml", "summarize"): _MUTATION_REASON,
    ("mutation-mutmut.yml", "mutants"): _MUTATION_REASON,
    ("test-mutation-cargo-post-hook.yml", "post-hook"): (
        "This job verifies the GitHub-hosted Actions post phase after the "
        "workflow checkout is relocated. Running it on Ubicloud would exercise "
        "a different runner environment rather than the boundary under test."
    ),
    ("dependabot-automerge.yml", "automerge"): (
        "A delayed-comment lane that waits on other checks rather than "
        "computing anything, and never blocks a developer."
    ),
    (
        "test-generate-coverage.yml",
        "test-generate-coverage-out-no-suffix",
    ): (
        "The job is the act fixture for generate-coverage's out step, not a "
        "lane of this repository's coverage, so it is dispatch only and no "
        "fork can reach it. It must nonetheless stay GitHub-hosted, because "
        "the act harness maps only ubuntu-latest: give this job the "
        "Ubicloud label the rule prefers and act prints 'Skipping "
        "unsupported platform' and runs no step, leaving the fixture that "
        "guards the composite-input collision testing nothing. The rest of "
        "the repository's self-tests take the Ubicloud label because they "
        "meet a real consumer's runner there; this one is never run by "
        "GitHub at all, so the placement buys it nothing and costs it the "
        "only execution it has."
    ),
}

#: The only jobs allowed to run on the GitHub-hosted Linux Arm runner, each
#: with the reason. The label sits outside the Linux placement rule, so a job
#: not named here could take it and bypass both the Ubicloud and the
#: fork-fallback contracts.
HOSTED_ARM_LINUX_JOBS: typ.Final[cabc.Mapping[tuple[str, str], str]] = {
    ("test-install-tool.yml", "installs-sccache-0-12-0"): (
        "The aarch64 musl sccache archive is proved only on real Arm hardware, "
        "and this repository has measured no Ubicloud Arm shape. The job's "
        "other legs are GitHub-hosted too."
    ),
    ("test-install-makeutil.yml", "install-makeutil"): (
        "The aarch64 musl binary and its digest are proved only on real Arm "
        "hardware, and this repository has measured no Ubicloud Arm shape. "
        "The job's x86_64 leg is GitHub-hosted too."
    ),
    ("test-install-makeutil.yml", "install-makeutil-cache-restore"): (
        "It restores the entry the aarch64 leg of `install-makeutil` saved, "
        "so it must run on the same architecture. The x86_64 leg is "
        "GitHub-hosted too."
    ),
    ("test-install-yaml-lint.yml", "install-yaml-lint"): (
        "The aarch64 actionlint and shellcheck archives are proved only on real "
        "Arm hardware, and this repository has measured no Ubicloud Arm shape. "
        "The job's x86_64 leg is GitHub-hosted too."
    ),
    ("test-install-nixie.yml", "install-nixie"): (
        "The aarch64 Merman archive is proved only on real Arm hardware, and "
        "this repository has measured no Ubicloud Arm shape. The job's other "
        "legs are pinned GitHub-hosted images chosen for their glibc."
    ),
    ("test-setup-rust-mold.yml", "installs-on-linux"): (
        "The aarch64 mold archive is proved only on real Arm hardware, and "
        "this repository has measured no Ubicloud Arm shape. The job's x86_64 "
        "leg is GitHub-hosted too."
    ),
}

#: Jobs that must run on Linux on every arm, each with the reason. The
#: placement rule skips a job with no Linux arm, which is right for a
#: macOS or Windows lane and wrong for one of these: moved to
#: `macos-15`, it would stop being checked at all while the only run of
#: its work left Linux.
LINUX_ONLY_JOBS: typ.Final[cabc.Mapping[tuple[str, str], str]] = {
    ("ci.yml", "coverage"): (
        "The only lane that measures coverage, and the one the CodeScene "
        "upload and the ratchet read. The baseline is keyed by runner.os, so "
        "moving it off Linux would compare against a baseline nothing writes."
    ),
}

#: Lanes that answer the fork problem by skipping rather than falling
#: back, with the reason and the guard that has to be there.
#:
#: Falling back is the default because a skip leaves an external
#: contribution with no Linux CI. It is the wrong answer only where the
#: hosted runner cannot prove what the job exists to prove, in which
#: case a fallback would make the job pass while testing nothing.
FORK_FALLBACK_EXEMPTIONS: typ.Final[cabc.Mapping[tuple[str, str], str]] = {
    ("test-ubicloud-sccache-proxy.yml", "reaches-the-proxy"): (
        "The job exists to prove sccache reaches Ubicloud's cache proxy, "
        "which is observable on an Ubicloud runner and nowhere else. A "
        "fallback to a GitHub-hosted runner would leave it green and "
        "proving nothing, so it skips a fork's pull request instead."
    ),
    ("test-ubicloud-sccache-proxy.yml", "selects-the-proxy-by-itself"): (
        "The job proves setup-rust selects Ubicloud's proxy on its own, "
        "which is observable on an Ubicloud runner and nowhere else, so "
        "it skips a fork's pull request rather than falling back."
    ),
}

#: The head-repository comparison an exempt lane must guard itself with.
#: Keyed on the head repository rather than on `github.repository`,
#: which is the base repository and matches a fork's pull request too.
FORK_SKIP_GUARD: typ.Final[str] = (
    "github.event.pull_request.head.repo.full_name == github.repository"
)

#: The one disjunct that may sit beside the guard. A workflow serving a
#: dispatch as well as a pull request has to let the dispatch through,
#: and a dispatch runs on the base repository, so there is no fork to
#: keep out on that arm. Written out exactly rather than matched loosely,
#: because this is the single escape the rule allows and a near miss
#: should fail rather than be accepted as close enough.
FORK_GUARD_EVENT_ESCAPE: typ.Final[str] = "github.event_name != 'pull_request'"

#: The other way the same arm is written: naming the one event the lane
#: also serves rather than excluding pull requests. A fork reaches this
#: repository through a pull request and through nothing else, so an arm
#: that requires a dispatch admits no fork either. Both spellings are
#: written out in full, and an arm naming any other event is refused,
#: because `github.event_name == 'pull_request'` has the same shape and
#: the opposite meaning.
FORK_GUARD_DISPATCH_ESCAPE: typ.Final[str] = "github.event_name == 'workflow_dispatch'"

#: The complete set of arms that keep a fork out without the comparison.
FORK_GUARD_ESCAPES: typ.Final[frozenset[str]] = frozenset(
    {FORK_GUARD_EVENT_ESCAPE, FORK_GUARD_DISPATCH_ESCAPE}
)

#: Jobs that only call another workflow. They occupy no runner and can
#: carry neither a label nor a ceiling.
CALLER_JOBS: typ.Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("dependabot-automerge-caller.yml", "automerge"),
        ("mutation-testing-caller.yml", "mutation"),
        ("test-delayed-pr-comment.yml", "delayed-comment"),
        ("test-dependabot-automerge.yml", "automerge"),
        ("test-mutation-cargo.yml", "mutation"),
        ("test-mutation-mutmut.yml", "mutation"),
    }
)
