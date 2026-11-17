---
kind: spec
id: lab-tasks
title: Operator tasks
layer: interfaces
version: 2
---

## Intent

Someone who checks the repo out on a box can find models worth trying there, look up existing recipes, and run the measurement harness, all through named `mise` tasks rather than remembered commands.

## Acceptance Criteria

- **[find-ranks-models-for-this-box]**: `mise run find` prints models ranked for the hardware it detects on the current machine, and flags given after `--` reach the ranking tool unchanged.
- **[registry-is-local-reference]**: `mise run registry` leaves a current copy of the recipe registry in `.registry/`, which git does not offer to add.
- **[harness-tasks-need-model-directory]**: `mise run bench`, `mise run ab` and `mise run ledger` run only from inside a `models/<slug>/` directory; anywhere else they exit non-zero and say where to run them.
- **[gpu-shows-occupancy]**: `mise run gpu` lists the processes holding GPU memory, the running containers, and the free system memory.

## Implementation Notes

- The ranking tool is `uvx --from git+https://github.com/wschenk/whichllm@feature/jetson-agx-thor whichllm`; the source is `WHICHLLM_SPEC` in the root `mise.toml`.
- The registry is `https://github.com/sybil-solutions/local-ai-registry`, cloned shallow. Recipes are under `registry/recipes/<vendor>/<card>/`, engine templates under `registry/engines/`.
- Harness tasks set `dir = "{{cwd}}"` so they run where they are invoked; `scripts/in-model-dir` checks for `configs/`, a `mise.toml`, and a parent directory named `models`.
- `bench` takes a config name and reads `configs/<name>.json`; the harness appends to `ledger.jsonl` in the current directory.
- `bench` and `ab` both serialize across all callers on a machine through the lock file `/tmp/inference-hillclimb.lock` (`QUEUE_LOCK` overrides it). `ab` holds it for the whole queue and runs the harness directly, so its runs do not re-take it.

## Verification

```bash
mise tasks
mise run find -- -n 3 --json | head            # models listed; flags honoured
mise run find -- hardware                      # shows the detected machine
mise run registry && git check-ignore -v .registry
(cd models && mise run bench -- base); echo "exit=$?"    # expect non-zero with guidance
mise run gpu
```

## Open Callouts

- `bench` and `ab` have not been run against a serving model in this repo; only their refusal paths and `ledger` on an empty ledger have been exercised.
- `mise run registry` has not been run; the registry was read from a separate clone.
