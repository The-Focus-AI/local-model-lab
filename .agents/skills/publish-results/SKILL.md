---
name: publish-results
description: "Publish clean, visual local-model-lab benchmark results on a machine fork and backport generic tooling upstream. Generates SVG charts with mise run report, writes a clear human-readable README.md (machine profile, results table, embedded charts, plain-English recipe guide, and test suite explainer), sets DEFAULT_MODEL for mise run serve, checks repo hygiene, updates GitHub description/topics, and syncs generic scripts/skills back to upstream local-model-lab."
---

# Publish Lab Results & Sync Tooling Upstream

Turn a checkout's raw `models/<slug>/` experiment files (`mise.toml`, `PLAN.md`, `THEORY.md`, `ledger.jsonl`, `gates-*.json`, `best-config.json`) into a clear, reproducible project showcase on your machine fork — and keep any generic lab improvements flowing back to upstream `The-Focus-AI/local-model-lab`.

Follow the reporting and hygiene rules in [AGENTS.md](../../../AGENTS.md) and `.claude/skills/inference-optimisation/references/publishing.md`. Never fabricate numbers, never commit payloads (`weights/`, `engine/`, `cache/`, `logs/`), and never leak tokens or personal paths.

---

## Step 1: Regenerate Charts & Cross-Check Data

From the repository root:

```bash
mise run report -- --stdout-table
```

This runs `scripts/render-report.py` across `models/*/` and writes four GitHub-safe SVG charts into `docs/charts/`:

1. `docs/charts/decode-speed.svg` — Short decode (`c1_decode`) vs verified `3/3` long-context decode and 4K no-draft bandwidth ceilings.
2. `docs/charts/prefill-speed.svg` — Cold `4K` vs `32K` prompt prefill throughput.
3. `docs/charts/speed-vs-memory.svg` — Peak memory footprint (`GiB`) vs decode speed (`tok/s`) against the local memory cap (`LAB_MEM_CAP_GIB`).
4. `docs/charts/gates-matrix.svg` — Stage 1 7-gate scorecard (`Load`, `Chat`, `Reasoning`, `Tools`, `Context`, `Speed`, `Vision`), distinguishing `PASS` from `THINK CAP` (truncated inside `<think>` due to small `gates.py` `max_tokens`).

Verify that `--stdout-table` agrees with every `models/<slug>/PLAN.md`, `best-config.json`, and `ledger.jsonl`:
- Report medians only; label single runs, thinking on vs off, and battery vs AC runs clearly.
- Keep `mise run report`'s output deterministic so re-running after any new benchmark updates all four SVGs cleanly.

---

## Step 2: Set the Fastest Default Server (`mise.toml`)

Ensure root `mise.toml` points `DEFAULT_MODEL` at the fastest **qualified** (or best verified) model slug on this machine, so anyone cloning/opening the fork can run:

```bash
mise run serve -- start
mise run chat
```

Verify without disturbing a running server:

```bash
mise run serve -- status
```

---

## Step 3: Update `README.md` for Humans

Keep the top `<!-- machine:start --> ... <!-- machine:end -->` block untouched (managed by `mise run init`) and structure `README.md` in this order:

1. **`## Machine`** — populated by `mise run init` (`whichllm` GPU, CPU, RAM + cap, OS).
2. **`## Current results`** — concise 7-column Markdown summary table (`Model | Engine | Status | Decode (tok/s) | Prefill 4K / 32K | Long Retrieval | Peak RAM`) + concise footnotes for thinking mode and special caveats.
3. **`## Visual benchmarks`** — embed `docs/charts/decode-speed.svg`, `docs/charts/prefill-speed.svg`, `docs/charts/speed-vs-memory.svg`, and `docs/charts/gates-matrix.svg` with one-sentence explanations of what each chart shows.
4. **`## What's in each recipe`** — a clear table and short plain-English breakdown for every `models/<slug>/`:
   - base weights + quantization (and size/memory trade-off),
   - inference engine + optimization mechanism (speculative decoding, custom Metal kernels, quantization, etc.),
   - when to choose it and the exact command (`MODEL=<slug> mise run serve -- start`),
   - plus a short legend of the files inside each `models/<slug>/` folder (`mise.toml`, `configs/`, `best-config.json`, `ledger.jsonl`, `gates-*.json`, `THEORY.md`, `PLAN.md`).
5. **`## How the tests work`** — brief plain-English guide to the 5 stages (`Gates`, `Baseline`, `Ceilings`, `Hill-climb`, `Stability`) and what each metric means (`c1_decode`, `Prefill`, `Long Retrieval 3/3`, `Peak RAM`).
6. **`## Key findings`** — numbered takeaways comparing engines, quantizations, speculative decoding behavior, and memory findings on this machine.
7. **`## Start`** — `mise trust && mise run init`, `hardware`, `find`, `new`, `serve`, `chat`, `report`.

---

## Step 4: Pre-Publish Hygiene Audit

Run before committing or pushing:

```bash
git status -uall --short
```

Confirm:
- **Zero** `weights/`, `engine/`, `cache/`, `logs/`, `.local/`, `boxes/`, `mise.local.toml`, `*.safetensors`, or `*.gguf` files are staged or untracked outside `.gitignore`.
- Grep tracked files (`README.md`, `AGENTS.md`, `mise.toml`, `scripts/`, `.agents/`, `models/*/`) for leaked secrets, `hf_` tokens, or personal credential paths before pushing.

---

## Step 5: Update GitHub Description & Topics

Use `gh` to keep the repository card informative on GitHub:

```bash
gh repo edit <owner/repo> \
  --description "<Machine summary & headline verified results, e.g. top tok/s per model>" \
  --add-topic local-llm --add-topic benchmarks --add-topic inference-optimization
```

Verify with:

```bash
gh repo view <owner/repo> --json description,repositoryTopics,url
```

---

## Step 6: Commit Fork & Backport Generic Tooling Upstream

1. Commit and push the machine fork:
   ```bash
   git add AGENTS.md README.md mise.toml docs/charts/ scripts/ models/ .agents/ .claude/
   git commit -m "Update benchmark results, charts, and recipe guide"
   git push origin main
   ```
2. If you added or improved **generic** lab tooling (`scripts/init-box`, `scripts/render-report.py`, `scripts/gates.py`, `scripts/chat-client.py`, `scripts/chat-harness.html`, `scripts/in-model-dir`, `.agents/skills/publish-results/`, generic `AGENTS.md` / `mise.toml` / `README.md` template sections):
   - Clone `The-Focus-AI/local-model-lab` to `/tmp/local-model-lab-upstream`.
   - Port **only generic changes** (`DEFAULT_MODEL = ""`, empty `## Current results`, uninitialized `<!-- machine:start -->` placeholder).
   - Verify syntax (`bash -n`, `python3 -m py_compile`), run `LAB_ROOT=/tmp/local-model-lab-upstream python3 /tmp/local-model-lab-upstream/scripts/render-report.py` on empty `models/`, and grep to ensure **zero** machine names, model slugs, or home-directory paths exist in upstream tracked files.
   - Commit, push `main` to `The-Focus-AI/local-model-lab`, update its GitHub description/topics if appropriate, and delete `/tmp/local-model-lab-upstream`.
