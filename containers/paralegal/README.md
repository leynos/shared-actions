# Paralegal qualification stopped at runner preflight

On 29 December 2026 the
[#807](https://github.com/leynos/shared-actions/issues/807) baseline at
`e4193921e37f79a246609f55f0c8eff17a81c23f` had no identified, owner-approved
ephemeral runner or independent resource profile. The repository runner
inventory returned zero. That count alone says nothing about hosted capacity or
approval. The available host was rohga. The fork replaces `RUSTC_WRAPPER` and
sends real compilations directly to its driver, bypassing managed admission
even inside a local container.

Reproduce the inventory and the read-only stop from the checkout root.

```sh
gh api repos/leynos/shared-actions/actions/runners --jq .total_count
uv run --locked --script containers/paralegal/preflight.py
```

With an active compiler wrapper the second command exits 2 before Docker or
Cargo starts. The diagnostic reports the wrapper first, even on rohga.

```json
{
  "schema": 1,
  "phase": "preflight",
  "status": "infrastructure_error",
  "platform": ["Linux", "x86_64"],
  "reason": "active compiler wrapper"
}
```

Exit 2 also covers unavailable controls and mismatched limits. Exit 3 means the
local resource snapshot matched but analysis remains outstanding. Neither exit
permits execution. Treat missing evidence after cancellation or runner loss as
unanalysed. The diagnostic has no build or analysis command.

## Candidate image inputs

The [recipe](Dockerfile) targets Linux amd64. Registry inspection verified the
platform and manifest digest of the Bookworm buildpack base. The builder checks
the [fork revision][fork] and its Cargo.lock checksum, fetches locked
dependencies including the Git revision, then builds offline. The fork's Linux
linker helper expects a Rustup layout. A builder-only link beneath
`/rustup/toolchains` resolves to the verified `/opt/toolchain` prefix. The
runtime inherits the same base and copies only the installed prefix from the
builder.

The [component hashes](nightly.sha256) come from the [dated manifest][nightly]
with SHA-256
`fd31233290e38a8faebd58c1bd6a2071e488c0ebdec73b3db04aa6f99dfeed50`. Installing
verified archives directly pins the minimal toolchain, rustc-dev and rust-src
without a bootstrap installer. The [probe](probe.sh) checks Cargo, rustc,
sysroot, the real driver version and loaded library paths, then exercises shim
initialization as UID 65532. These are expected identities. The image has never
been built or probed. The fork embeds build time, so record the actual output
digest for each build. Requalify every pin change from scratch.

[fork]: https://github.com/leynos/paralegal/tree/4f8e7587eef0a22e20fc669bc5a182d10c7e38fc
[nightly]: https://static.rust-lang.org/dist/2026-04-20/channel-rust-nightly.toml

## Conditions for resuming

The runner owner must supply an approved, disposable, single-job Linux amd64 VM
with four vCPUs, 8 GiB RAM and 64 GiB disk, plus a trusted means of verifying
its identity, lifetime and workload placement outside the checkout. Never use
rohga or fall back to a general runner.

1. Complete the host launcher against that profile. Require a dedicated daemon,
   BuildKit workers, containers and compiler descendants under the same
   `paralegal.slice` on [cgroup v2][kernel]. Require `cpu.max` of
   `400000 100000`, 7 GiB memory, zero swap and 512 PIDs. Inspect actual child
   membership and enforce a 40-minute build and 10-minute invocation including
   provisioning. Run the watchdog outside the slice. On expiry kill the subtree
   and verify `populated 0` before releasing the VM.
2. Enforce separate bounded filesystems under `/srv/paralegal` for `builder`
   (36 GiB), `work` (16 GiB) and `reports` (2 GiB). Confirm the actual storage
   routes, including temporary files and daemon data, and exercise each limit.
   The snapshot checks mount capacities and device separation only.
   [Container limits][docker] alone cannot establish these boundaries.
3. Build from the restricted context in this directory. Record the recipe
   commit, Linux platform digest and probe output. Verify the digest again on a
   fresh runner. Use reviewed source without credentials or Git metadata, a
   read-only input mount and a fresh writable work copy. Fetch locked public
   dependencies separately. Disable networking for extraction and policy, drop
   capabilities, prevent privilege escalation and use a read-only image. Never
   mount the engine socket, host tool homes or a shared target.
4. Require a real compile trace, strict extraction and independently checked
   graph coverage before exposing a reusable invocation. Compare analysis flags
   and effective compiler with the ordinary build. Require an allowed flow and
   a bypass violation naming the expected root and sink. Reject stale, missing,
   malformed or ambiguous graphs, incomplete markers or roots, failed
   extraction, missing tools, crashes and timeouts. Distinguish confirmed
   compiler mismatch from missing coverage and infrastructure failure.
5. Preserve bounded logs and JSON outside container control. Measure one cold
   and three warm runs per control, warming only the pinned image and locked
   dependencies. Record build, pull, fetch, extraction and policy times,
   process peak RSS, subtree memory and PID peaks, disk use, image and cache
   transfer and storage, runner minutes and cost. Stop on any exceeded budget.

[kernel]: https://docs.kernel.org/admin-guide/cgroup-v2.html
[docker]: https://docs.docker.com/engine/containers/resource_constraints/

No graph, policy result, supported semantics, runtime measurements, cost, pilot
image digest or workflow revision exists yet. Keep enrolment closed for
[ViewKomment](https://github.com/leynos/vk/issues/579) and
[Gauss](https://github.com/leynos/gauss/issues/399). They can proceed
independently after qualification, subject to Gauss having production
boundaries. Netsuke retains its RFC 0028 and ADR 0037 compiler requirements.
Keep any future manual and opt-in pull request checks advisory until each
repository has measured its own production policy and decided on promotion.
