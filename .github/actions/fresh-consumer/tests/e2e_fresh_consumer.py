#!/usr/bin/env python3
"""Run whole checks, builds included, against the synthetic registry.

These builds are kept out of the timed pytest suite. The `test-fresh-consumer`
workflow runs this script, and it can be run by hand:

    python3 .github/actions/fresh-consumer/tests/e2e_fresh_consumer.py

Negative control: a candidate that admits the too-new dependency must fail and
name it, while its resolver-3 control passes. The corrected candidate must pass.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from fc_admission import admit
from fc_check import Request, check
from fc_fixtures import TOO_NEW, build_fixture, host_toolchain
from fc_summary import summary


def _expect(condition: object, what: str) -> None:
    """Stop with a named failure unless *condition* holds."""
    if not condition:
        sys.exit(f"FAILED: {what}")
    print(f"ok: {what}")


def _run(root: Path, requirement: str, canary: str | None = None) -> tuple[dict, Path]:
    """Package a candidate, check it as a release candidate and report."""
    host = host_toolchain()
    if host is None:
        sys.exit("FAILED: rustup cannot name a cargo")
    fixture = build_fixture(root, host, requirement=requirement, canary=canary)
    ordinary = check(
        Request("workspace", fixture.workspace / "Cargo.toml"), fixture.runtime
    )
    print(summary(ordinary))
    offered = root / "offered"
    shutil.copytree(
        fixture.runtime.work / "package-target" / "package",
        offered,
        ignore=shutil.ignore_patterns("tmp-*"),
    )
    shutil.rmtree(fixture.runtime.work)
    release = check(
        Request("candidate", fixture.workspace / "Cargo.toml", offered),
        fixture.runtime,
    )
    _expect(release["verdict"] == ordinary["verdict"], "both callers agree")
    problems = admit(
        release,
        offered,
        fixture.runtime.cargo(host.version),
        fixture.runtime.work,
    )
    _expect(bool(problems) == (release["verdict"] == "fail"), "admission follows")
    return release, offered


def _published_versions(root: Path) -> None:
    """Check two published versions of one library in one registry run."""
    host = host_toolchain()
    if host is None:
        sys.exit("FAILED: rustup cannot name a cargo")
    fixture = build_fixture(root, host, requirement="1")
    specs = ("jm5fx-solo@1.0.0", "jm5fx-solo@1.1.0")
    request = Request("registry", fixture.workspace / "Cargo.toml", packages=specs)
    report = check(request, fixture.runtime)
    print(summary(report))
    _expect(
        [(e["version"], e["verdict"]) for e in report["libraries"]]
        == [("1.0.0", "pass"), ("1.1.0", "pass")],
        "two published versions of one library are each built from the registry",
    )


def main() -> int:
    """Run the negative and positive controls.

    Returns
    -------
    int
        0; any unmet expectation exits with a message instead.
    """
    with tempfile.TemporaryDirectory(prefix="fc-e2e-") as directory:
        root = Path(directory)
        broken, _ = _run(root / "broken", "1")
        _expect(broken["verdict"] == "fail", "the too-new dependency fails")
        for library in broken["libraries"]:
            selection = library["selections"][0]
            crates = selection["failure"]["too_new"]
            _expect(
                [(c["name"], c["rust_version"]) for c in crates]
                == [("jm5fx-floor", TOO_NEW)],
                f"{library['name']} names jm5fx-floor and its rust-version",
            )
            _expect(
                selection["control"]["failure"] is None,
                f"{library['name']}: the resolver-3 control builds",
            )
        front = broken["libraries"][1]["selections"][0]
        _expect(
            [c["name"] for c in front["substitutions"]]
            == ["jm5fx-core", "jm5fx-front"],
            "siblings resolve to each other's candidates",
        )
        fixed, offered = _run(root / "fixed", "=1.0.0")
        _expect(fixed["verdict"] == "pass", "the corrected candidate passes")
        _expect(
            all(
                s["control"]["resolved"] and not s["control"]["built"]
                for lib in fixed["libraries"]
                for s in lib["selections"]
            ),
            "the control is reported, unbuilt, when resolver 2 passes",
        )
        print(f"admitted: {sorted(p.name for p in offered.iterdir())}")
        hollow, _ = _run(root / "hollow", "=1.0.0", "fn main() {}\n")
        _expect(
            hollow["verdict"] == "fail",
            "a canary that never names the library fails",
        )
        allows = "#![allow(unused_crate_dependencies)]\nfn main() {}\n"
        allowed, _ = _run(root / "allows", "=1.0.0", allows)
        _expect(allowed["verdict"] == "fail", "a canary cannot allow the lint away")
        _published_versions(root / "published")
        panics = "fn main() {\n    assert_eq!(jm5fx_core::value(), 2);\n}\n"
        broken_run, _ = _run(root / "panics", "=1.0.0", panics)
        _expect(
            broken_run["libraries"][0]["selections"][0]["failure"]["stage"] == "run",
            "a canary that fails when run is reported",
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
