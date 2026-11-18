# Verify deploy

- Timestamp: 2026-11-18T00:48:40Z
- Scope: all effective rules (5 local packs, 0 standards)
- gitHead: `af7e870-dirty`
- Mode: live read-only checks, plus isolated drills (`mktemp` `LAB_ROOT`, stub `nvidia-smi` / `docker`, scratch skill update). One scratch `mise run ab` entered `bench.py` because `flock` is missing; that process crashed inside `Server()` and left no server.
- Result: 16 pass, 2 fail, 6 inconclusive, 0 waived

| Pack | Pass | Fail | Inconclusive | Waived |
|---|---:|---:|---:|---:|
| foundation/box-profile@3 | 4 | 1 | 0 | 0 |
| foundation/model-workspace@3 | 5 | 0 | 0 | 0 |
| foundation/tuning-skill@1 | 2 | 0 | 1 | 0 |
| interfaces/lab-tasks@4 | 5 | 0 | 0 | 0 |
| orchestration/test-suite@4 | 0 | 1 | 5 | 0 |

No prior `docs/runs/` existed, so no person waiver was carried forward.

## Fail

### [no-machine-profile-tracked] foundation/box-profile@3

HEAD `af7e870` still contains `boxes/thor.md` and `boxes/thor.env`, and the same commit's docs and `mise.toml` still name that machine. The working tree has the references removed (the two box files are staged deletions; the other edits are unstaged). That removal is not a commit.

Proposal: commit the staged deletion and the unstaged edits that remove the references. Leave commit `af7e870` in history.

### [one-gpu-job-per-box] orchestration/test-suite@4

`flock` is not installed. `mise run bench` on a legal cap exits 127 before `bench.py`, after printing a wait message that is false on this machine (`flock: command not found`). `mise run ab` uses vendored `queue.sh`, which has no `set -e`: the same missing `flock` printed `command not found` and `bench.py` still ran (`QUEUE_DONE`, task exit 0). Two `ab` runs can therefore execute together.

Proposal: hold `/tmp/inference-hillclimb.lock` in `scripts/in-model-dir` with Python `fcntl.flock` for both `bench` and `ab`, and run `queue.sh` as a child of that holder. Leave the vendored skill unchanged unless the same guard is taken upstream.

## Inconclusive

### [skill-reachable-by-any-agent] foundation/tuning-skill@1

`AGENTS.md` line 247 names the skill path, and the files are in `.claude/skills/inference-optimisation/`. No Claude Code session was started, so its skill list was not observed.

Proposal: start a Claude Code session in this checkout and confirm it lists `inference-optimisation`, or record a person waiver if the directory placement and the `AGENTS.md` path are enough.

### [gates-recorded-before-status] orchestration/test-suite@4

No `models/*/PLAN.md` exists. D-5 does not waive the gate table.

Proposal: re-verify after a model status is `gated` or later and the gate table records load, chat, reasoning, tools, context, and speed.

### [baseline-uses-standard-settings] orchestration/test-suite@4

No model is baselined.

Proposal: re-verify after a model has `configs/base.json` and a flag-free ledger line at the standard settings (six decode samples, fixed prompt panel, cold prefill 4096 and 32768, long context at half the window).

### [ceilings-use-measured-hardware] orchestration/test-suite@4

No model `THEORY.md` exists.

Proposal: re-verify after a model ceilings document states measured bandwidth and peak compute from a live `mise run hardware` reading and names no machine. Do not commit the whichllm output.

### [accepted-change-beat-both-controls] orchestration/test-suite@4

No accepted experiment and no ledger of controls.

Proposal: re-verify after an accepted experiment has a control ledger line before it and one after it, with the target metric higher than both.

### [best-config-holds-full-context] orchestration/test-suite@4

No model status is `qualified`.

Proposal: re-verify after the best config's ledger shows retrieval `3/3` at about half and about full context, with peak memory under the checkout cap.

## Left in place

- `.local/machine.env` sha1 `9cf088f684381a723660dd2890d7b3df5228a311` (unchanged).
- `.registry/` is a shallow clone at `1c43bde`, gitignored.
- Scratch model `models/zz-verify` was removed. No server was left running. The GPU lock file was removed.
- whichllm stdout from `mise run hardware` and `mise run find` stayed in `/tmp` and was not copied into this run.
- Nothing was committed.
