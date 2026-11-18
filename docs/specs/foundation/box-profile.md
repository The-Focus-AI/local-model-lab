---
kind: spec
id: box-profile
title: Local memory cap
layer: foundation
version: 3
---

## Intent

The repo does not record which machine it is on. whichllm detects that when it is run, and the result is not stored. A record of a different machine belongs in a fork, not in a file added here. The limit on how much memory a model run may use comes from what the checkout's machine actually has, measured into a file git ignores.

## Invariants

- **[no-machine-profile-tracked]** (*NEVER*): A machine inventory, a hostname, or whichllm's hardware listing is committed to this repo.

## Acceptance Criteria

- **[init-derives-memory-cap]**: `mise run init` with no model loaded reports and records a memory cap equal to the memory available at that moment minus a reserve, and running it again leaves the recorded cap unchanged unless `--force` is given.
- **[init-refuses-while-model-loaded]**: `mise run init` records nothing and exits non-zero while a process is holding GPU memory.
- **[runs-respect-box-cap]**: `mise run bench` and `mise run ab` start no run for a config that sets no memory cap or sets one above the checkout's recorded cap, and start none where `mise run init` has not been run.
- **[machine-profile-not-tracked]**: `git check-ignore` matches `.local/machine.env` and `boxes/`, and `git ls-files` lists neither.

## Implementation Notes

- The cap is stored in `.local/machine.env` as `LAB_MEM_CAP_GIB`. Git ignores `.local/` and `boxes/`. Scripts source the file; the root `mise.toml` does not, because a fresh clone does not have it yet (D-8).
- Reserve is the larger of 4 GiB and 5% of total. The cap is rounded down to a whole GiB.
- Unified memory: available is system memory available (`MemAvailable` on Linux, free + inactive + speculative pages on Darwin). Discrete GPU: available is `memory.total - memory.used` from `nvidia-smi`, when that total is numeric. No numeric total means unified.
- Where `/proc/sys/vm/drop_caches` exists and sudo is passwordless, `init` drops caches before reading, because a GPU driver can keep freed pages pooled after a server stops.
- The cap covers the whole stack for one model run; it is a ceiling for `memory.cap_gib` in a run config, which may be set lower.
- Architecture is `mise run hardware` (`whichllm hardware`). It prints and writes no file.

## Verification

```bash
mise run gpu                                   # confirm nothing is loaded
mise run init -- --force && cat .local/machine.env
awk -F= '/AVAILABLE_IDLE|RESERVE|CAP_GIB/{print}' .local/machine.env    # cap == floor(available - reserve)
mise run init                                  # second run: reports existing values, file unchanged
git check-ignore -v .local/machine.env boxes/sample.md
git ls-files .local boxes                      # expect no paths
# runs-respect-box-cap: in a scratch model directory, configs with no memory.cap_gib and with a cap above
# LAB_MEM_CAP_GIB must both be refused by `mise run bench -- <name>` before any request is sent
```

## Open Callouts

- The discrete-GPU branch has not been run on a discrete-GPU machine.
- **[init-refuses-while-model-loaded]** has not been exercised; no model was loaded when `init` was written.
