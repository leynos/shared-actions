//! Hold the Python runtime observation fixed across the deprecation boundary.
#![deny(deprecated)]

#[test]
fn runtime_matches_sys_version() {
    use pyo3::prelude::*;

    Python::attach(|py| {
        let expected = py
            .import("sys")
            .unwrap()
            .getattr("version")
            .unwrap()
            .extract::<String>()
            .unwrap();
        #[cfg(not(feature = "migrated"))]
        let actual = py.version();
        #[cfg(feature = "migrated")]
        let actual = Python::version_str();
        assert_eq!(actual, expected);
    });
}
