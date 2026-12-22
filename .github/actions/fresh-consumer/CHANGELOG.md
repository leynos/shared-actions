# Changelog

## Unreleased

- First version: check published libraries as a new resolver-2 consumer at
  their declared `rust-version`, from packaged archives, with a canary, and
  admit release archives against the report (`fresh-consumer-admit`).
- Skip a pull request that changes nothing a consumer could see.
