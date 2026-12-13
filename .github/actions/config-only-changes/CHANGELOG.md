# Changelog

All notable changes to the `config-only-changes` action will be documented in
this file.

## v1.0.0 (Unreleased)

- Add the action. It reads a pull request's changed files, including
  renamed-from paths, and outputs `config-only` when every one matches the list
  of files no CI job reads. It outputs `false` on every other event and fails
  open when the file list is unreadable, empty or possibly truncated.
