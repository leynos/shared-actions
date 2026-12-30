# Dependency migration canaries, version 1

Run `bash tests/migration-canaries/check.sh` from the repository root on a
Linux development host with stable Rust, Python development headers and Cargo
access to the locked dependencies. Set `PYO3_PYTHON` to the absolute path of
the Python interpreter under test. Record that interpreter's version,
`rustup show active-toolchain`, `cargo --version --verbose` and the feature set
with the log. This manual comparison schedules no jobs.

## Read the first failure

- The SHA-2 fixture uses sha2 0.11.0 without defaults. That release has
  **no std feature**. The obsolete advice in Netsuke #477 fails dependency
  selection before compilation. The fixture checks that failure separately.
- `old-format` isolates the missing LowerHex implementation.
  `wrong-trait` passes the new type to an old Digest bound. Neither feature
  belongs in a supported build. Running all features defeats the experiment.
- `legacy` legitimately keeps both generations in separate calls. Compare
  unchanged bytes, including newlines, against sha2 0.10.9. Preserve the prefix
  and two lowercase digits per byte. For streaming consumers test partial
  reads, errors and memory bounds in the owning project.
- Both PyO3 manifests compile the same test. First observe the runtime
  string on 0.28.3. Require the deprecation diagnostic on 0.29.2 before
  switching to `Python::version_str()` with `migrated`. Compare with the live
  interpreter's `sys.version`. The bridge and build configuration need separate
  experiments if they fail.

A passing fixture establishes only this boundary. In each consumer run strict
lint, the actual optional combinations, MSRV and instrumented graphs, and the
package's own behaviour and installation gates. Import the freshly built wheel
and execute native code on the claimed ABI and platform. A skipped,
fallback-only or unexecuted check leaves that claim open.

## Campaign index

GitHub status checked on 29 December 2026. A closed issue records its owner's
disposition. It does not certify a new build.

- SHA-2 formatting landed in
  [Whitaker #296](https://github.com/leynos/whitaker/pull/296). Completed
  reports include the following issues.

  - [Netsuke #477](https://github.com/leynos/netsuke/issues/477)
  - [Stilyagi #97](https://github.com/leynos/stilyagi/issues/97)
  - [Ortho-config #400](https://github.com/leynos/ortho-config/issues/400)
  - [Corbusier #165](https://github.com/leynos/corbusier/issues/165)
  - [Zamburak #90](https://github.com/leynos/zamburak/issues/90)
  - [Wildside #446](https://github.com/leynos/wildside/issues/446)

  [Stilyagi #107](https://github.com/leynos/stilyagi/issues/107) is a duplicate.

- [Chutoro #214](https://github.com/leynos/chutoro/issues/214) describes an
  intentional older pin to avoid duplicate generations. Its current default
  branch lockfile resolves sha2 0.11.3. Check current policy before grouping.
- [TEI Rapporteur #185](https://github.com/leynos/tei-rapporteur/issues/185)
  remains open. Its binding manifest still requests 0.28.3.
  [Cuprum #589](https://github.com/leynos/cuprum/issues/589) closed a separate
  maturin synchronization problem.
- For CLI boundaries use the merged
  [Polythene #143](https://github.com/leynos/polythene/pull/143) and
  [Lading #395](https://github.com/leynos/lading/pull/395) comparisons.
  Preserve separate stdout, stderr and exit status.

## Reuse a diagnosis

Key each report by package source, version boundary and first failure class,
then identify the consumer manifest, features and target. Link the existing
owner from [#588](https://github.com/leynos/shared-actions/issues/588). Record
base, head, tested merge, event, tool and action pins, and the first diagnostic
with its job URL. Compare a fixed control, dependency alone, necessary family
updates and the source fix separately. If the control fails identically,
attribution remains unknown. Distinguish exposure from reproduction and
validation. Pilot one consumer per usage class before expanding. Keep new
comparisons within existing read-only job budgets.
