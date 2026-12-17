# Repository layout

## Packaging test support

The shared packaging test-support modules divide fixture support by
responsibility:

| Module                                | Responsibility                                                                                                                      |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `test_support/packaging_records.py`   | Defines `PackagingConfig` metadata, `PackagingProject` source and entrypoint paths, and `BuildArtefacts` target and man-page paths. |
| `test_support/packaging_lifecycle.py` | Clones packaging projects and manages source scopes.                                                                                |
| `test_support/packaging_manpages.py`  | Discovers man pages.                                                                                                                |
| `test_support/packaging_outputs.py`   | Normalizes package formats, removes previous packages, and discovers generated packages.                                            |
| `test_support/packaging_paths.py`     | Calculates and validates private paths.                                                                                             |
| `test_support/packaging_toolchain.py` | Provides the rustup installation lock.                                                                                              |
| `test_support/packaging_targets.py`   | Preserves existing imports as a compatibility facade for the split modules.                                                         |

See the [developer guide](developers-guide.md#shared-packaging-test-support)
for fixture usage, lifetimes, locking, and failure handling.
