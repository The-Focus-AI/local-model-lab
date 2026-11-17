---
kind: spec
id: test-suite
title: Model test suite
layer: orchestration
version: 3
---

## Intent

Every model tried in the lab goes through the same staged suite, so that a number recorded for one model means the same thing as a number recorded for another, and a claim that a configuration is "best" has evidence behind it in the model's directory.

## Invariants

- **[one-gpu-job-per-box]** (*NEVER*): Two benchmark runs started through the lab's tasks execute on the same box at the same time.

## Acceptance Criteria

- **[gates-recorded-before-status]**: A model whose experiment log says `gated` or later has a result recorded in its gate table for each of load, chat, reasoning, tools, context and speed, with reasoning allowed to be "n/a" only for a model without a thinking mode.
- **[baseline-uses-standard-settings]**: A model whose log says `baselined` or later has a `base` config and a ledger line for it with no flags, measured with six decode samples, the fixed prompt panel, cold prefill at 4,096 and 32,768 tokens, and a long-context request at half the context window.
- **[ceilings-use-measured-hardware]**: A model's ceilings document takes memory bandwidth and peak compute from values its box file records as measured, with the method and date.
- **[accepted-change-beat-both-controls]**: Every experiment the log marks accepted has ledger lines for a control run before and after it, and its target metric is higher than in both.
- **[best-config-holds-full-context]**: A model whose log says `qualified` has ledger lines for its best config showing exact retrieval of all needles with the document at about half and at about the full context window, and peak memory under the box's memory cap.

## Implementation Notes

- Stages and status names, in order: preflight, gates (`gated`), baseline (`baselined`), ceilings, hill-climb (`tuned`), stability (`qualified`). `AGENTS.md` holds the operator-facing procedure.
- The harness reports exact retrieval as `long.retrieval` of `3/3`, and failures as `flags` (`LOOP`, `REQ_FAIL`, `MEM_CAP`) or `ok: false`.
- Token counts come from the server's usage statistics, never from streamed chunks; the speed gate floor is 15 tok/s single-user decode.
- Accepting a change also requires that no other metric regresses by more than about 3%; run-to-run noise is 5 to 10%.
- Box-specific traps that change measurements (on `thor`: memory held by the driver after a server stops) are recorded once, in `boxes/<box>.md`.

## Verification

```bash
# per model directory
grep -n '^- Status:' models/*/PLAN.md
sed -n '/^## Gates/,/^## Log/p' models/<slug>/PLAN.md
(cd models/<slug> && mise run ledger)
python3 -c 'import json,sys;[print(d["name"],d.get("flags"),d.get("long",{}).get("retrieval"),d.get("mem_peak_gib")) for d in map(json.loads,open(sys.argv[1]))]' models/<slug>/ledger.jsonl
sed -n '/^## Measured/,/^## /p' boxes/$(hostname -s).md
# one-gpu-job-per-box: start `mise run bench` or `mise run ab` while another is running; the second says it is waiting and starts only when the first ends
```

## Open Callouts

- The chat, reasoning and tools gates have no runner; they are done by hand until a gate script exists (D-5).
- `boxes/thor.md` records memory bandwidth and peak compute as "not measured", so **[ceilings-use-measured-hardware]** cannot be met on `thor` yet.
- No model has been through any stage yet, so none of these criteria has been observed passing.
