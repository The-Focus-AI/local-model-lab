---
kind: spec
id: box-profile
title: Box profile and memory cap
layer: foundation
version: 1
---

## Intent

The repo is generic and gets configured for whichever machine it is checked out on. The limit on how much memory a model run may use comes from what that machine actually has, worked out when the checkout is first configured, rather than from a number someone typed in.

## Acceptance Criteria

- **[init-derives-memory-cap]**: `mise run init` on a machine with no model loaded reports and records a memory cap equal to the memory available at that moment minus a reserve, and running it again leaves the recorded cap unchanged unless `--force` is given.
- **[init-refuses-while-model-loaded]**: `mise run init` records nothing and exits non-zero while a process is holding GPU memory.
- **[runs-respect-box-cap]**: `mise run bench` and `mise run ab` start no run for a config that sets no memory cap or sets one above the box's recorded cap, and start none on a box where `mise run init` has not been run.

## Implementation Notes

- The cap is stored in `boxes/<box>.env` as `LAB_MEM_CAP_GIB`, which the root `mise.toml` loads with `_.file`; the file is tracked.
- Reserve is the larger of 4 GiB and 5% of total. The cap is rounded down to a whole GiB.
- Unified memory: available is `MemAvailable` from `/proc/meminfo`. Discrete GPU: available is `memory.total - memory.used` from `nvidia-smi`. A machine is treated as unified when `nvidia-smi` gives no numeric total (on `thor` it reports "Not Supported").
- With passwordless sudo, `init` runs `vm.drop_caches=3` before reading, because a GPU driver can keep freed pages pooled after a server stops and make memory look used.
- The cap covers the whole stack for one model run; it is a ceiling for `memory.cap_gib` in a run config, which may be set lower.

## Verification

```bash
mise run gpu                                   # confirm nothing is loaded
mise run init -- --force && cat boxes/$(hostname -s).env
awk -F= '/AVAILABLE_IDLE|RESERVE|CAP_GIB/{print}' boxes/$(hostname -s).env    # cap == floor(available - reserve)
mise run init                                  # second run: reports existing values, file unchanged
# runs-respect-box-cap: in a scratch model directory, configs with no memory.cap_gib and with a cap above
# LAB_MEM_CAP_GIB must both be refused by `mise run bench -- <name>` before any request is sent
```

## Open Callouts

- The discrete-GPU branch has not been run on a discrete-GPU machine.
- **[init-refuses-while-model-loaded]** has not been exercised; no model was loaded when `init` was written.
