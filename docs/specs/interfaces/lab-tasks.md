---
kind: spec
id: lab-tasks
title: Operator tasks
layer: interfaces
version: 4
---

## Intent

Someone who checks the repo out can see what machine they are on, find models worth trying there, look up existing recipes, and run the measurement harness, all through named `mise` tasks rather than remembered commands. The architecture listing is printed and not saved.

## Acceptance Criteria

- **[hardware-is-printed-not-stored]**: `mise run hardware` prints the architecture whichllm detects on the current machine and writes no file in the repo.
- **[find-ranks-models-for-this-box]**: `mise run find` prints models ranked for the hardware it detects on the current machine, and flags given after `--` reach the ranking tool unchanged.
- **[registry-is-local-reference]**: `mise run registry` leaves a current copy of the recipe registry in `.registry/`, which git does not offer to add.
- **[harness-tasks-need-model-directory]**: `mise run bench`, `mise run ab` and `mise run ledger` run only from inside a `models/<slug>/` directory; anywhere else they exit non-zero and say where to run them.
- **[gpu-shows-occupancy]**: `mise run gpu` exits zero and reports GPU compute processes when a GPU tool answers, container status when the container runtime answers, and free system memory. A missing tool or a runtime that is not running does not fail the task.

## Implementation Notes

- `WHICHLLM_SPEC` in the root `mise.toml` is `git+https://github.com/wschenk/whichllm` at commit `6062dceced482452a0dfa8969fb2ddf9de154b58`. `mise run hardware` runs `uvx --from "$WHICHLLM_SPEC" whichllm hardware` and does not redirect it. `mise run find` runs `uvx --from "$WHICHLLM_SPEC" whichllm` and appends arguments given after `--`.
- A `mise` task script must not contain `{{ }}`. mise treats that as its own template, so a Docker format string never reaches Docker (D-9). `mise run gpu` uses plain `docker ps`.
- The registry is `https://github.com/sybil-solutions/local-ai-registry`, cloned shallow. Recipes are under `registry/recipes/<vendor>/<card>/`, engine templates under `registry/engines/`.
- Harness tasks set `dir = "{{cwd}}"` so they run where they are invoked; `scripts/in-model-dir` checks for `configs/`, a `mise.toml`, and a parent directory named `models`.
- `bench` takes a config name and reads `configs/<name>.json`; the harness appends to `ledger.jsonl` in the current directory.
- `bench` and `ab` both serialize across all callers on a machine through the lock file `/tmp/inference-hillclimb.lock` (`QUEUE_LOCK` overrides it). `ab` holds it for the whole queue and runs the harness directly, so its runs do not re-take it.

## Verification

```bash
mise tasks
mise run hardware                               # prints architecture; repo tree unchanged
git status --short                              # hardware run adds nothing
mise run find -- -n 3 --json | head            # models listed; flags honoured
mise run registry && git check-ignore -v .registry
(cd models && mise run bench -- base); echo "exit=$?"    # expect non-zero with guidance
mise run gpu
```

## Open Callouts

- `bench` and `ab` have not been run against a serving model in this repo; only their refusal paths and `ledger` on an empty ledger have been exercised.
- `mise run registry` has not been run; the registry was read from a separate clone.
- `mise run hardware` has not been executed in this checkout, so **[hardware-is-printed-not-stored]** has not been observed.
