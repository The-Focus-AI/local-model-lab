# __SLUG__ — experiment log

- Box: `__BOX__` (hardware facts: `../../boxes/__BOX__.md`)
- Started: __DATE__
- Status: **new** (new → gated → baselined → tuned → qualified; see AGENTS.md)

## Targets and constraints

- Metrics, in priority order:
- Memory cap (GiB, whole stack): <!-- LAB_MEM_CAP_GIB from boxes/__BOX__.env, or lower if the user set a tighter target -->
- Context that must stay stable (tokens):
- Concurrency at full context:
- Quality trades allowed: lossless only

## Why this model

<!-- The `mise run find` line that put it on the list, any registry recipe it started from, and why this quant and engine. -->

## Pins

<!-- Copy from mise.toml whenever they change: weights repo@rev, engine@ref. -->

## Results

| Metric | Baseline | Now | Ceiling | How measured |
|---|---:|---:|---:|---|
| c1 decode | | | | |
| cN decode | | | | |
| Prefill 4K / 32K / long | | | | |
| KV capacity | | | | |
| Startup / TTFT | | | | |
| Peak memory | | | | |

## Gates

| Gate | Result | Date | Config | Notes |
|---|---|---|---|---|
| load | | | | |
| chat | | | | |
| reasoning | | | | |
| tools | | | | |
| context | | | | |
| speed | | | | |

## Log

<!-- One entry per experiment, newest last: timestamp, config name, the one thing changed, numbers against
     both neighbouring controls, verdict (accepted / rejected), and the reason. Failures stay in. -->
