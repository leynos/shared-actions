# Determine Release Modes

Normalize GitHub Actions event payloads into release workflow decision flags.

This action determines whether a workflow is a dry run, should publish to a
release, and should upload workflow artefacts based on the triggering event
type and optional input overrides.

## Inputs

| Name      | Description                                                 | Required | Default |
| --------- | ----------------------------------------------------------- | -------- | ------- |
| `dry-run` | Override dry-run mode (auto-detected from event when empty) | no       | `""`    |
| `publish` | Override publish flag (auto-detected from event when empty) | no       | `""`    |

A `workflow_dispatch` accepts only values that agree with its forced dry run:
`dry-run` may be empty or `true`, and `publish` may be empty or `false`. Any
other value is refused, so a manual rehearsal cannot be asked to publish.

## Outputs

| Name                               | Description                                                           |
| ---------------------------------- | --------------------------------------------------------------------- |
| `dry-run`                          | `"true"` or `"false"` indicating dry-run mode                         |
| `should-publish`                   | `"true"` or `"false"` indicating whether to publish to a release      |
| `should-upload-workflow-artifacts` | `"true"` or `"false"` indicating whether to upload workflow artefacts |

## Usage

### Basic usage (auto-detect from event)

```yaml
- uses: ./.github/actions/determine-release-modes
  id: modes

- name: Publish release
  if: steps.modes.outputs.should-publish == 'true'
  run: echo "Publishing..."
```

### With explicit overrides

```yaml
- uses: ./.github/actions/determine-release-modes
  id: modes
  with:
    dry-run: "true"
    publish: "false"
```

### Remote usage

```yaml
- uses: leynos/shared-actions/.github/actions/determine-release-modes@v1
  id: modes
```

## Behaviour

The action derives modes based on the GitHub event type:

| Event               | Default dry-run | Default publish  | Artefacts      |
| ------------------- | --------------- | ---------------- | -------------- |
| `push` (tag)        | `false`         | `true`           | Uploaded       |
| `workflow_call`     | From inputs     | From inputs      | If not dry-run |
| `pull_request`      | `true`          | `false`          | None           |
| `workflow_dispatch` | `true` (forced) | `false` (forced) | None (forced)  |

### Rules

1. **Tag pushes** (`push` event): Always publish and upload artefacts unless
   explicitly overridden.

2. **Workflow calls** (`workflow_call`): Respect the caller's `dry-run` and
   `publish` inputs. Default to non-dry-run with no publishing.

3. **Pull requests** (`pull_request`): Default to dry-run mode for safety.
   Publishing and artefact uploads are disabled.

4. **Dry-run override**: When dry-run is enabled (explicitly or by default),
   publishing is automatically disabled regardless of the `publish` input.

5. **Artefact uploads**: Artefacts are uploaded whenever `dry-run` is `false`.

6. **Manual dispatches** (`workflow_dispatch`): Always a dry run, never a
   publication, and never an artefact upload. The trigger exists for on-demand
   rehearsal, and a contradictory input is refused rather than overridden.

7. **Input payloads**: `workflow_call` and `pull_request` reject a non-mapping
   `inputs` payload. A manual dispatch may carry `"inputs": null`, which it
   treats as no inputs.

## Release History

See [CHANGELOG](CHANGELOG.md).
