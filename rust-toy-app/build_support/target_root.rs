//! Derives the Cargo target root from a build script's `OUT_DIR`.
//!
//! Shared by `build.rs` and the `target_root` integration test, which cannot
//! otherwise exercise build-script code.

use std::path::{Path, PathBuf};

/// Derives the Cargo target root from `OUT_DIR`'s ancestor structure.
///
/// `OUT_DIR` is `<target-root>[/<target>]/<profile>/build/<pkg>/out` on older
/// Cargo releases and `<target-root>[/<target>]/<profile>/build/<pkg>/<hash>/out`
/// on newer ones. Rather than counting levels, this walks up to the first
/// directory named `build` whose parent is named `profile`, then strips the
/// optional target triple component. Only a `build` directory that sits exactly
/// two or three components above `out_dir` qualifies, so an unrelated
/// `<profile>/build` higher in the path is never mistaken for the real one.
///
/// # Errors
///
/// Returns an error when no `build` directory under a `profile` directory is
/// found among the ancestors of `out_dir`.
pub fn derive_target_root(
    out_dir: &Path,
    target: &str,
    profile: &str,
    build_script: &Path,
) -> std::io::Result<PathBuf> {
    let profile_dir = find_profile_dir(out_dir, profile).ok_or_else(|| {
        std::io::Error::other(format!("unexpected OUT_DIR profile: {}", out_dir.display()))
    })?;
    let profile_parent = profile_dir
        .parent()
        .ok_or_else(|| structure_error(out_dir))?;
    // Cargo compiles build scripts for the host. Without --target the
    // executable shares the profile's build directory with OUT_DIR, even
    // when the user named the target root after the host triple. An explicit
    // --target (including the host triple) puts OUT_DIR in a separate tree.
    if name_is(profile_parent, target) && !build_script.starts_with(profile_dir.join("build")) {
        let root = profile_parent
            .parent()
            .ok_or_else(|| structure_error(out_dir))?;
        Ok(root.to_path_buf())
    } else {
        Ok(profile_parent.to_path_buf())
    }
}

/// Returns whether `path`'s final component is named `expected`.
fn name_is(path: &Path, expected: &str) -> bool {
    path.file_name().and_then(|name| name.to_str()) == Some(expected)
}

/// Builds the error for an `OUT_DIR` whose ancestors are too shallow.
fn structure_error(out_dir: &Path) -> std::io::Error {
    std::io::Error::other(format!(
        "unexpected OUT_DIR structure: {}",
        out_dir.display()
    ))
}

/// Returns whether `dir` is the `build` directory of `profile`, sitting two or
/// three components above `out_dir`.
fn is_profile_build_dir(dir: &Path, out_dir: &Path, profile: &str) -> bool {
    name_is(dir, "build")
        && dir.parent().is_some_and(|parent| name_is(parent, profile))
        && out_dir
            .strip_prefix(dir)
            .is_ok_and(|suffix| matches!(suffix.components().count(), 2 | 3))
}

/// Returns the `<profile>` directory above `out_dir`, if its `build` directory
/// is among the ancestors.
fn find_profile_dir<'a>(out_dir: &'a Path, profile: &str) -> Option<&'a Path> {
    out_dir
        .ancestors()
        .find(|dir| is_profile_build_dir(dir, out_dir, profile))
        .and_then(Path::parent)
}

/// Prefer Cargo's explicit target directory before inspecting the build layout.
///
/// # Errors
///
/// Returns an error if no override exists and the layout cannot be resolved.
pub fn resolve_target_root(
    configured: Option<PathBuf>,
    out_dir: &Path,
    target: &str,
    profile: &str,
) -> std::io::Result<PathBuf> {
    if let Some(root) = configured {
        return Ok(root);
    }
    derive_target_root(
        &out_dir.canonicalize()?,
        target,
        profile,
        &std::env::current_exe()?.canonicalize()?,
    )
}
