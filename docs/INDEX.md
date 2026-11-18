# local-model-lab — spec index

A workbench repo for finding, running and tuning local models. whichllm detects the machine at runtime and that detection is not stored. Each model gets a self-contained directory, and tuning follows a vendored skill. `AGENTS.md` at the repo root is the operator-facing procedure; the packs below state what must hold.

## Spec packs

| Layer | Pack | Covers |
|---|---|---|
| foundation | [box-profile](specs/foundation/box-profile.md) | The gitignored memory cap, and the rule that a machine profile is never committed |
| foundation | [model-workspace](specs/foundation/model-workspace.md) | One directory per model, payload kept inside it and out of git, pins tracked |
| foundation | [tuning-skill](specs/foundation/tuning-skill.md) | The vendored `inference-optimisation` skill and its provenance |
| interfaces | [lab-tasks](specs/interfaces/lab-tasks.md) | The `mise` tasks an operator runs |
| orchestration | [test-suite](specs/orchestration/test-suite.md) | The staged suite every model goes through, and what counts as evidence |

## Ledgers

- [decisions.jsonl](decisions.jsonl): append-only record of why things are the way they are.
- `standards/`: external standards. None adopted yet.
- `runs/`: verification runs. None yet.

## Defaults

| Setting | Value | Where |
|---|---|---|
| Architecture | printed by whichllm, not stored | `mise run hardware` |
| Memory cap | measured by `mise run init`, gitignored | `LAB_MEM_CAP_GIB`, `.local/machine.env` |
| Skill path | `.claude/skills/inference-optimisation` | `LAB_SKILL`, root `mise.toml` |
| Model ranking tool | `whichllm` at commit `6062dce` | `WHICHLLM_SPEC`, root `mise.toml` |
| Served port for a model | 8000 | `PORT`, model `mise.toml` |

## Validate

```bash
node --experimental-strip-types .agents/skills/spec-refactor/scripts/check-specs.ts
```
