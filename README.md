# local-model-lab

A workbench for finding, running and tuning local models on one machine. Each model gets its own folder holding its weights, its engine and its caches. Git keeps the recipe and the measurements, never the downloads.

<!-- machine:start -->
## Machine

*Not initialized yet.* Run `mise run init` on your target machine to detect hardware with `whichllm`, set the local memory cap, and update this section for that machine.
<!-- machine:end -->

## Current results

| Model | Engine | Status | Decode (tok/s) | Prefill 4K / 32K | Long Retrieval | Peak RAM |
|---|---|---|---:|---:|---|---:|
| *(none yet)* | — | — | — | — | — | — |

## Visual benchmarks

Run `mise run report` after benchmarking models to generate SVG charts in `docs/charts/` (`decode-speed.svg`, `prefill-speed.svg`, `speed-vs-memory.svg`, `gates-matrix.svg`) and embed them here. Use `.agents/skills/publish-results/SKILL.md` to refresh the charts, recipe guide, GitHub metadata, and upstream tooling.

## Inside a model recipe

Each `models/<slug>/` folder keeps everything needed to reproduce one model/quant/engine pairing (while weights, venvs, caches, and logs stay gitignored):

- `mise.toml` — exact weights revision, engine ref/build steps, and isolated `./cache` env vars.
- `configs/*.json` & `best-config.json` — launch commands, prompt panel settings, and `cap_gib` memory limit.
- `gates-*.json` — Stage 1 HTTP request/response evidence across the 7 capability gates.
- `ledger.jsonl` — append-only JSONL record of every benchmark run (`ok`, tok/s, peak RAM, flags).
- `ceiling.json` & `THEORY.md` — measured hardware ceilings vs. checkpoint byte math.
- `PLAN.md` — experiment log, baselines, A/B verdicts, and caveats.

## How the tests work

Every model moves through the five-stage suite in [AGENTS.md](AGENTS.md):

1. **Preflight:** Confirms AC power, a quiet GPU, and `LAB_MEM_CAP_GIB` from `mise run init`.
2. **Gates (`scripts/gates.py`):** Seven pass/fail checks (`load`, `chat`, `reasoning`, `tools` round-trip, `context` needle at ~85% of window, `speed`, and optional `vision`).
3. **Baseline (`mise run bench`):** Measures median single-stream decode (`c1_decode` across 6 fixed 512-token prompts), cold `4K`/`32K` prefill, verified `3/3` long-context needle retrieval, and peak physical RAM.
4. **Ceilings (`mise run ceiling`):** Derives memory-bandwidth and FLOP limits from measured hardware probes.
5. **Hill-climb & Stability (`mise run ab`):** Interleaved `ctl-a cand ctl-b` comparisons and full-context checks before promoting `best-config.json`.

## Start

```bash
mise trust && mise run init       # detect hardware with whichllm, set memory cap, update README.md
mise run hardware                 # print what whichllm detects here
mise run find                     # rank models for this machine
mise run new -- <slug>            # create models/<slug>/ for one of them
mise run serve -- start           # start DEFAULT_MODEL (or MODEL=<slug> mise run serve -- start)
mise run chat                     # start the local HTML/JS chat client on http://127.0.0.1:8088/
mise run report                   # generate SVG benchmark charts in docs/charts/
```

Then follow [AGENTS.md](AGENTS.md): it covers downloading, installing an engine, and the test suite every model goes through. `mise tasks` lists every command.

## One checkout per machine

Do not copy or move a checkout from one machine to another. The memory cap is measured where you are and gitignored, engines are built for that hardware, and the downloads are tens of gigabytes that git deliberately ignores.

The upstream template starts generic. On a fork or fresh checkout for your target machine, run `mise run init` to detect hardware with `whichllm`, write the local memory cap to `.local/machine.env` (gitignored), and update the `## Machine` section above to describe that machine. To benchmark another machine, fork the upstream repo and run `mise run init` there.

What travels cleanly from upstream into forks: the scripts, tasks, skills, and templates. What stays in a machine's fork: its `## Machine` summary, `## Current results`, `docs/charts/`, `models/<slug>/mise.toml` pins, configs, ledger, and experiment log.

## Upstream projects

| Project | What the lab uses it for |
|---|---|
| [inference-optimisation-skill](https://github.com/sybil-solutions/inference-optimisation-skill) | The tuning method and benchmark scripts. Copied into `.claude/skills/inference-optimisation/`; `UPSTREAM` there records the commit, and `mise run skill-update` refreshes it. |
| [whichllm](https://github.com/wschenk/whichllm) | Detects this machine and ranks models for it. `mise run hardware` prints the detection; `mise run find` ranks. Nothing is copied in. |
| [local-ai-registry](https://github.com/sybil-solutions/local-ai-registry) | Published recipes to start from. `mise run registry` clones it into `.registry/`, which git ignores. |

## Where things are

- [AGENTS.md](AGENTS.md): layout, workflow and the test suite.
- [docs/INDEX.md](docs/INDEX.md): the spec packs and the decision log.
- [.agents/skills/publish-results/SKILL.md](.agents/skills/publish-results/SKILL.md): skill for generating SVG charts, updating `README.md`, syncing GitHub metadata, and backporting generic tooling upstream.
