//! Tests for the build script's `OUT_DIR` target-root derivation across the
//! Cargo layouts that place a hash level under `build/<pkg>/` or omit it.

#[path = "../build_support/target_root.rs"]
mod target_root;

use std::path::{Path, PathBuf};

use proptest::prelude::*;
use rstest::rstest;
use target_root::derive_target_root;

const TARGET: &str = "x86_64-unknown-linux-gnu";

/// Simulate the executable that Cargo always builds for the host.
fn host_script(root: &str, profile: &str) -> PathBuf {
    Path::new(root)
        .join(profile)
        .join("build/pkg/build-script-build")
}

/// Derive the target root from each supported build layout.
#[rstest]
#[case::host_root_named_like_target(
    "/w/x86_64-unknown-linux-gnu/debug/build/pkg/out",
    "debug",
    "/w/x86_64-unknown-linux-gnu"
)]
#[case::legacy_host("/w/target/debug/build/pkg/out", "debug", "/w/target")]
#[case::hashed_host("/w/target/debug/build/pkg/0123abcd/out", "debug", "/w/target")]
#[case::legacy_triple(
    "/w/target/x86_64-unknown-linux-gnu/release/build/pkg/out",
    "release",
    "/w/target"
)]
#[case::hashed_triple(
    "/w/target/x86_64-unknown-linux-gnu/release/build/pkg/0123abcd/out",
    "release",
    "/w/target"
)]
fn derives_the_target_root(#[case] out_dir: &str, #[case] profile: &str, #[case] expected: &str) {
    let root = derive_target_root(
        Path::new(out_dir),
        TARGET,
        profile,
        &host_script(expected, profile),
    )
    .expect("layout matches");
    assert_eq!(root, PathBuf::from(expected));
}

/// Reject layouts that do not place `build/` under the profile directory.
#[rstest]
#[case::wrong_profile("/w/target/debug/build/pkg/out", "release")]
#[case::no_build_dir("/w/target/debug/pkg/out", "debug")]
#[case::unrelated_outer_build("/w/debug/build/project/target/ci/build/pkg/0123abcd/out", "debug")]
fn rejects_unrecognised_layouts(#[case] out_dir: &str, #[case] profile: &str) {
    let error = derive_target_root(
        Path::new(out_dir),
        TARGET,
        profile,
        &host_script("/w/target", profile),
    )
    .expect_err("layout does not match");
    assert!(error.to_string().contains("unexpected OUT_DIR"));
}

proptest! {
    #[test]
    fn derives_root_across_cargo_layouts(
        target in "[a-z0-9_][a-z0-9_-]{0,40}",
        profile in "[a-z][a-z0-9_-]{0,20}",
        explicit_target in any::<bool>(),
        hashed in any::<bool>(),
        same_profile in any::<bool>(),
    ) {
        let profile = if same_profile { &target } else { &profile };
        let root = Path::new("workspace").join(&target);
        let mut out = root.clone();
        if explicit_target {
            out.push(&target);
        }
        out.push(profile);
        out.push("build/pkg");
        if hashed {
            out.push("abcd");
        }
        out.push("out");
        let script = root.join(profile).join("build/pkg/build-script-build");
        let derived = derive_target_root(&out, &target, profile, &script)?;
        prop_assert_eq!(derived, root);
    }

    #[test]
    fn configured_directory_wins_even_with_invalid_layout(
        parts in prop::collection::vec("[a-z][a-z0-9_-]{0,16}", 1..6)
    ) {
        let root: PathBuf = parts.iter().collect();
        let resolved = target_root::resolve_target_root(
            Some(root.clone()), Path::new("out"), TARGET, "debug",
        )?;
        prop_assert_eq!(resolved, root);
    }

    #[test]
    fn shallow_layouts_explain_failure(
        parts in prop::collection::vec("[a-z]{1,10}", 0..3)
    ) {
        let out: PathBuf = parts.iter().collect::<PathBuf>().join("out");
        let error = derive_target_root(&out, TARGET, "debug", &host_script("target", "debug"))
            .expect_err("shallow layout");
        prop_assert!(error.to_string().contains("unexpected OUT_DIR"));
    }
}
