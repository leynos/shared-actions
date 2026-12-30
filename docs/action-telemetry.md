# Composite action outcomes

A caller opts in per invocation with `telemetry: "true"`. The action writes one
line to standard output for collection from the existing job log. Log access
follows repository permissions. No endpoint, token, additional permission or
network request is required. Leave the input unset to omit the record. A lost
runner may leave no record. Absence never implies success.

```text
DF12_ACTION_V1 install-whitaker cache=hit path=local failure=none
```

Read fields in the order shown. Count records by the fixed action name and the
following labels. Reject unknown versions and values.

- `cache` describes the installer restore. Use `hit`, `miss`, `disabled` or
  `unknown`. A partial match counts as a miss.
- `path` describes the selected route. Use `local` for an existing binary,
  `download` for a release archive or `unknown` before selection.
- `failure` identifies the stage. Use `input`, `preparation`, `installer`,
  `bootstrap` or `none`. Preparation includes interrupted setup.

Producers map step outcomes to constants. Never interpolate caller values,
versions, filesystem paths, error messages or secrets. Reporting is best effort
and cannot change the installation result. Keep the marker separate from the
single [job record](adrs/adr-0008-ci-telemetry-start-and-finish.md).
