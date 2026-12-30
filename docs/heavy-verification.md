# Evidence for bounded verification

Use [the observation policy](../workflow_scripts/heavy_verification.py) with
the execution inventory shared with mutation workflows. A green command alone
cannot establish which checks ran. Keep the tool invocation and parsing in the
consumer until two actual consumers share a format.

## Run a lane

1. Construct `Budget` before provisioning. Reserve time for setup and
   uploads. Keep the runner, parallelism and existing job ceiling. Record the
   actual model, preemption, branch, thread or property bounds with the
   configuration digest. Preserve the consumer's toolchain and flags.
2. Collect the requested identifiers independently from discovery. Include
   package, target and ignored-test selection. For example, a separate Loom
   package needs its own inventory. Avoid global configuration flags.
3. Map terminal model results from the test report and verified harnesses
   from the proof summary into `ExecutionEvidence`. List-only output, skips,
   compiler errors and missing reports cannot count as execution. Keep the
   rejection of a deliberately false proof or injected model failure distinct
   from an infrastructure error.
4. Save `Checkpoint.record()` as JSON at phase boundaries and after
   bounded batches, replacing a temporary file atomically on the same
   filesystem. Mark unfinished observations interrupted. Preserve the last
   seed, shrunk case or harness ID and attach the original diagnostics,
   configuration and peak resource samples. A hard cancellation can prevent the
   last upload. Record the last confirmed work only.
5. Call `verify(observation)` for the terminal gate. A partial checkpoint
   is replay evidence, never authority to advance a baseline. Require a
   positive model or proof alongside negative controls.

For fuzzing, build the image and corpus first. Keep build diagnostics on
failure and leave the image ID absent. Run a bounded in-image probe, then read
the engine's iteration counter. Only triage identifiers returned by
`FuzzProgress.harvest()`. Use the recorded local image ID with pulling
disabled. A seeded crash must appear in the harvested inventory. A real
unexpected crash still fails the lane.

## Pilot and scope

The synthetic fixtures exercise policy only. Before adoption replay a healthy
Loom and Verus run, inject one invalid control in each and retain the reports.
Replay a property timeout with its seed and compare a failed image build with a
successful seeded crash harvest. Pin the verified shared revision in each
consumer. Keep consumer models, Criterion baselines, runtime scheduling and
image repair in their respective repositories.

## Replay an observation

From the checkout run
`python3 -m workflow_scripts.verify_heavy < observation.json > checkpoint.json`.
Exit status 0 requires complete evidence, 1 preserves an unsuccessful
checkpoint, and 2 rejects malformed input. Use a separate input file so a
failed invocation cannot overwrite the last good checkpoint. This synthetic
example expects one real check and one deliberately invalid control.

<!-- tested-example: control -->
```json
{
  "source_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "configuration_digest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "tool": "model fixture v1",
  "bounds": {"case": 3, "shrink": 2, "process": 5, "step": 6, "job": 8, "reserve": 2},
  "expected_ids": ["model", "negative"],
  "controls": ["negative"],
  "outcomes": [["model", "passed"], ["negative", "rejected"]],
  "elapsed_seconds": 4,
  "interrupted": false,
  "replay": "seed-42",
  "reason": "finished"
}
```

For a fuzz adapter add a `fuzz` object with `image_id` (null on build failure),
`probe_passed`, `iterations` and `crashes`. Use the same identifiers for seeded
crashes and controls. Preserve the build error in `reason`.
