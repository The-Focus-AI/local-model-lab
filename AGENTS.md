# local-model-lab

A workbench for finding out how to run and tune local models. The repo is generic: check it out on a machine, try models there, and commit what you learned. Each model gets its own directory that holds everything it needs, and git keeps the recipe and the evidence but never the payload.

This file defines how the lab is laid out and the test suite every model goes through.

## The rules that shape everything

1. **One directory per model, and everything stays inside it.** Weights, the engine (source checkout, venv, build), every cache and every log live under `models/<slug>/`. Nothing goes in `~/.cache`, `~/models` or any shared folder. Deleting the directory removes the model completely.
2. **Git tracks the recipe, not the payload.** Tracked: `mise.toml` (the pins), `configs/`, `ledger.jsonl`, `PLAN.md`, `THEORY.md`, and any setup scripts. Ignored: `weights/`, `engine/`, `cache/`, `logs/`.
3. **Everything is pinned.** Weights by full commit hash, engines by source commit, package version or image digest. A pin changes only as a logged experiment.
4. **One GPU job at a time on a box.** Check with `mise run gpu` before launching anything.
5. **Tuning follows the `inference-optimisation` skill.** Its ground rules are not optional here. This file adds the lab's layout and the order of the suite; where they overlap, the skill's rule is the rule.

## Layout

```
AGENTS.md                 this file
mise.toml                 lab-wide tools, environment and tasks
models/<slug>/            one per model being worked on (see below)
templates/model/          what `mise run new` copies
scripts/                  small helpers behind the mise tasks
.claude/skills/inference-optimisation/   the tuning skill, vendored (UPSTREAM records the commit)
.registry/                optional reference clone of the recipe registry (ignored)
.local/machine.env        memory cap for this checkout, written by `mise run init` (ignored)
```

A model directory:

```
models/<slug>/
  mise.toml        pins and environment: weights repo and revision, engine and ref, cache locations   [tracked]
  PLAN.md          targets, pins, results table, gate table, log of every experiment                  [tracked]
  THEORY.md        ceilings for this model on this box                                                [tracked]
  configs/         one JSON per benchmark run                                                         [tracked]
  ledger.jsonl     one line per run, appended by the harness                                          [tracked]
  best-config.json the current best, once there is one                                                [tracked]
  weights/         downloaded weights                                                                 [ignored]
  engine/          engine source, venv, build output                                                  [ignored]
  cache/           Hugging Face, uv, pip, torch, JIT and compile caches                               [ignored]
  logs/            server and build logs                                                              [ignored]
```

The model directory is the skill's "experiment directory". Run the harness from there.

**Slugs** are lowercase and name the model plus whatever tells attempts apart, for example `deepseek-v4.1-flash-1017`. A different quantization or engine that you want to keep side by side gets its own slug. A slug does not name a machine.

**The upstream repo stays generic; each machine uses its own fork initialized by `mise run init`.** Running `mise run init` detects the machine via `whichllm`, writes `LAB_MEM_CAP_GIB` to `.local/machine.env` (gitignored), and updates `README.md`'s `## Machine` section to describe that specific machine. Re-run `mise run init -- --force` after changing what else runs here. Run `mise run hardware` whenever you want to print live `whichllm` hardware info, and fork the repo to track a different machine.

## Tasks

Run `mise tasks` for the list. From the repo root:

| Task | What it does |
|---|---|
| `mise run init` | Detect hardware with `whichllm`, update `README.md`, and set the local cap in `.local/machine.env` (gitignored) |
| `mise run hardware` | Print the architecture `whichllm` detects here |
| `mise run find -- <flags>` | Rank models for the machine `whichllm` detects |
| `mise run registry` | Clone or update the recipe registry into `.registry/` |
| `mise run new -- <slug>` | Create `models/<slug>/` from the template |
| `mise run serve -- [start\|stop\|status]` | Start, stop, or inspect the default fastest model server (`DEFAULT_MODEL`, overridable with `MODEL=<slug>`) |
| `mise run chat` | Start the local HTML/JS chat client (`http://127.0.0.1:8088/`) |
| `mise run report` | Generate SVG benchmark charts in `docs/charts/` from `models/*/` data |
| `mise run gpu` | Show what is on the GPU and how much memory is free |
| `mise run skill-update` | Re-vendor the skill from upstream |

From inside `models/<slug>/`:

| Task | What it does |
|---|---|
| `mise run fetch` | Download the pinned weights into `./weights` |
| `mise run setup` | Install the pinned engine into `./engine` (you write this per engine) |
| `mise run bench -- <name> [--long N]` | One run of `configs/<name>.json`, appended to `ledger.jsonl` |
| `mise run ab -- ctl-a cand ctl-b` | Serialized, interleaved runs |
| `mise run ledger` | Print the ledger as a table |
| `mise run ceiling -- ceiling.json` | Theoretical ceilings |
| `mise run size` | Disk used, by part |

## Workflow

### 0. Initialize the machine and set the local cap

```bash
mise run init        # detect hardware with whichllm (updates README.md) and write memory cap (gitignored)
mise run hardware    # print live whichllm detection any time
```

### 1. Choose a candidate

```bash
mise run find -- -c 128k --profile coding      # any whichllm flags; add --json for machine-readable output
mise run registry                               # then search .registry/ for an existing recipe
```

- `whichllm` is `uvx --from git+https://github.com/wschenk/whichllm whichllm`, pinned by commit in the root `mise.toml`. It detects the machine it runs on. Use it to choose. Do not use `whichllm run` or `whichllm bench`: they download into a shared cache, which breaks rule 1.
- In the registry, look for the model first, then for the card closest to what `mise run hardware` just printed. Recipes are in `.registry/registry/recipes/<vendor>/<card>/`, engine templates in `.registry/registry/engines/`, older and community material in `.registry/data/`.
- A registry recipe is a starting point, not a result. Its numbers were measured elsewhere.
- Write in `PLAN.md` why this model, quantization and engine were picked; `README.md` holds the machine summary.

### 2. Create the directory and fill in the pins

```bash
mise run new -- <slug>
cd models/<slug>
```

Edit `mise.toml`: `WEIGHTS_REPO`, `WEIGHTS_REV` (full commit hash), `ENGINE`, `ENGINE_REF`. Fill in the targets and constraints at the top of `PLAN.md`; ask the user only for the ones that are missing and change what you do.

### 3. Download and install, inside the directory

- `mise run fetch` downloads the weights to `./weights` with no shared cache.
- Write the `setup` task so that it installs the engine into `./engine` from the pin, and can be re-run from an empty directory. Build from source into `engine/src`, put Python environments in `engine/venv` (`uv venv engine/venv`), and send build output to `logs/`.
- The directory's `mise.toml` already points `HF_HOME`, `XDG_CACHE_HOME`, `UV_CACHE_DIR`, `PIP_CACHE_DIR`, `TORCH_HOME` and the JIT cache variables at `./cache`. If an engine has its own cache variable, add it there. After a first launch, check that `~/.cache` did not grow.
- Gated repositories need a token. Put `HF_TOKEN` in a `mise.local.toml` (ignored), never in a tracked file.
- **Docker engines** are the one exception to "everything in the directory": image layers live in Docker's store. Pin the image by digest in `ENGINE_REF`, mount `./weights` read-only, and mount `./cache` over the container's cache directory so compile caches persist here.

### 4. Run the test suite

See the next section. Every launch command lives in a `configs/<name>.json`, so the ledger line and the command that produced it can always be matched.

### 5. Leave the machine clear

When you finish or hand back: drain and stop the server, confirm with `mise run gpu` that nothing is on the GPU, and say what you left running or changed. If memory stays high after a stop, some GPU drivers keep freed pages pooled; `mise run init -- --force` drops those caches when the OS allows it, before the next measurement.

## The test suite

A model moves through five stages in order. Record the current stage in the `Status:` line of `PLAN.md`. A stage counts only if its evidence is in the directory.

| Stage | Status after | Evidence |
|---|---|---|
| 0. Preflight | (required before every run) | noted in `PLAN.md` |
| 1. Gates | `gated` | gate table in `PLAN.md` |
| 2. Baseline | `baselined` | `configs/base.json`, a ledger line, the Baseline column |
| 3. Ceilings | (needed before stage 4) | `THEORY.md`, `ceiling.json` |
| 4. Hill-climb | `tuned` | one config and one log entry per experiment, `best-config.json` |
| 5. Stability | `qualified` | long-context and soak ledger lines for the best config |

### Stage 0: preflight

Before any run:

- `mise run hardware` matches this session's hardware (and `README.md`'s `## Machine` section is initialized from `mise run init`).
- `mise run gpu` shows no other model process and no other model container.
- Free memory is what this machine should have when idle. If a server was just stopped and memory has not come back, re-run `mise run init -- --force` before trusting the next number.
- Other load (containers, a desktop session, other agents) is either stopped or written into that model's log as load during the run. Do not start a machine profile.
- `mise run init` has been run in this checkout. Every config sets `memory.cap_gib` to `LAB_MEM_CAP_GIB` or lower; `mise run bench` and `mise run ab` refuse a config with no cap or a higher one.

### Stage 1: gates

Six pass/fail checks, the same six the registry requires of a recipe. All must pass before any number from this model is trusted.

| Gate | Passes when |
|---|---|
| **load** | The server becomes healthy and `/v1/models` lists the served name |
| **chat** | A short question gets a short correct answer with finish reason `stop` |
| **reasoning** | Thinking comes back separated from content, and the answer is correct. Mark "n/a" for a model with no thinking mode |
| **tools** | Full round trip: the model calls a tool, receives the result, and quotes a code from that result in its reply |
| **context** | A needle in a document filling about 85% of the context window is returned exactly |
| **speed** | Single-user decode is at least 15 tok/s, counted from server usage stats |

Also check **vision** if the model has it.

How to run them today, with the server up:

```bash
python3 scripts/gates.py --base-url http://127.0.0.1:<port> --model <served-name> --ctx <window> \
    --out models/<slug>/gates-<tag>.json [--no-thinking] [--vision] [--min-tps 15]
```

`scripts/gates.py` runs all six gates (standard library only) and writes every gate's request and response evidence into the JSON, which is tracked next to `PLAN.md`; it exits non-zero if a gate fails. `--no-thinking` marks the reasoning gate `n/a` for a model with no thinking mode. `--vision` adds the optional vision gate: a solid-red PNG built with the standard library, which the model must call red. It starts nothing, so bring the server up first (and down after).

- `context` and `speed` are also measured by the harness: `mise run bench -- base --long <0.85 × context>` gives `startup_s`, `c1_decode` and `long.retrieval` (must be `3/3`). Use the harness numbers for the results table and `gates.py` for the pass/fail decision; run the context gate at the window that must stay stable, not at a larger advertised maximum.
- `speed` runs with thinking off, because a thinking model streams its reasoning before its answer and the two are not comparable. Say that next to the number.
- The registry's `lab/lab.py` implements the same gates and is worth reading when a gate is ambiguous.

A failed gate is a finding. Log it and fix it, or record why the model stops here.

### Stage 2: baseline

One unmodified run of the engine's sensible default launch, as `configs/base.json`, with the suite's standard settings:

| Setting | Value |
|---|---|
| Decode samples | 6, median reported (`--reps 6`) |
| Prompts | the harness's fixed six-prompt panel, 512 output tokens each |
| Temperature | 0.6 |
| Concurrency | 4 (`"concurrency": 4`), or the user's target N |
| Cold prefill lengths | 4,096 and 32,768 tokens (`"prefill_lengths"`) |
| Long context | half the context window (`--long`) |
| Thinking | off for speed runs (`extra_body`), and say so next to every number |
| Memory | watchdog on, with `memory.cap_gib` at this checkout's `LAB_MEM_CAP_GIB` (or lower, if the user set a tighter target) and a `memory.probe` |

Metrics recorded per run: `startup_s`, `ttft_short_ms`, `c1_decode`, `cN_aggregate`, `prefill_<L>`, `long` (prefill, decode, retrieval), `mem_peak_gib`, and flags (`LOOP`, `REQ_FAIL`, `MEM_CAP`).

Change these settings only for a stated reason, and then use the changed settings for every run you compare against.

A run with any flag, or with `ok: false`, is not a baseline.

### Stage 3: ceilings

Before optimising, compute what this machine can do with this model (`references/ceilings.md` in the skill):

1. Run `mise run hardware`. Use a measured bandwidth and measured peak compute. A spec-sheet figure from `whichllm` (including the summary in `README.md`) is not a measurement; measure it (the skill's method) before it goes into a ceiling.
2. Write the model's component sizes to `ceiling.json` and run `mise run ceiling -- ceiling.json`.
3. Put the output in `THEORY.md`, and state which of the user's targets are above the ceiling, with the arithmetic. Record the measured numbers.

### Stage 4: hill-climb

Follow the skill's loop and lever order. The rules that decide whether a result counts:

- One change per experiment, in its own config, derived from the current best.
- Every candidate runs between two controls: `mise run ab -- ctl-a cand ctl-b`.
- Accept only if the candidate beats **both** neighbouring controls on its target metric and regresses nothing else by more than about 3%. Run-to-run noise is 5 to 10%; a single surprising win gets repeated.
- Every experiment gets a `PLAN.md` log entry with numbers, verdict and reason, including the ones that failed. Never rerun a rejected experiment without a new reason.
- Never force-kill a server mid-request. Abort, wait for the drain, then stop with a timeout.
- Three levers in a row inside noise is a plateau: write a STATUS section and hand back, unless told to keep going.

### Stage 5: stability

A config is "best" only after it passes, on that exact config:

1. Long-context retrieval with the document at about 50% of the context, then about 100%: `mise run bench -- <best> --long <N>`, `retrieval` must be `3/3` both times.
2. A soak with N concurrent full-length requests, if the KV pool is sized for N users.
3. A greedy (temperature 0) output comparison against the previous best, if the change was claimed to be lossless.
4. Peak memory under the cap for all of the above.

Publishing a recipe upstream is a further step with its own requirements (clean build from pins, the gates on that build, proof it matches the best). Follow `references/publishing.md` in the skill, and do it only when asked.

## Reporting

Every report on a model starts with the results table from `PLAN.md`: metric, baseline, now, ceiling, how measured. Then: what produced the gains, what limits further gains, what was not verified, and what you left running.

- Use medians, and label single runs as single runs.
- Say which harness and settings each number came from. Numbers measured with thinking on and off, or cold and warm, are not comparable.
- Say plainly when a stage was skipped or a gate was done by hand.
- Update the `## Current results` table in `README.md` whenever a model is added, advances a stage, or records new best numbers, keeping it a simple, concise Markdown summary table (short headline numbers per column; full configs, gates, and caveats stay in `PLAN.md`). Run `mise run report` (or follow `.agents/skills/publish-results/SKILL.md`) to refresh `docs/charts/*.svg`, the recipe breakdown in `README.md`, and GitHub repo metadata.

## Safety and hygiene

- Do not stop, restart or remove containers and processes this lab did not start without asking.
- Never use `pkill -f` or `pgrep -f` patterns that could match your own shell.
- Detach long queues so they survive an agent restart: `setsid nohup mise run ab -- ctl-a cand ctl-b > queue.log 2>&1 < /dev/null &`.
- Tokens and passwords go in `mise.local.toml` or a mode-600 file. Never print them, commit them, or put their paths in anything published.
- Before committing, run `git status` and confirm no weights, caches, logs, `.local/`, or `boxes/` are staged.
- A machine-specific local path or host quirk stays in this checkout's ignored `.local/`, or in that machine's fork rather than upstream.

## Using the skill

- Claude Code loads it automatically from `.claude/skills/inference-optimisation/`.
- The spec and publishing skills (`spec-extract`, `spec-refactor`, `verify-deploy`, `publish-results`) live in `.agents/skills/` and are linked into `.claude/skills/` so Claude Code loads them too. The spec skills maintain `docs/specs/` and `docs/decisions.jsonl`, and `publish-results` guides chart generation, `README.md` updates, GitHub metadata, and upstream backports.
- Other agents: read `.claude/skills/inference-optimisation/SKILL.md` before tuning, and its `references/` files when it points to them.
- The skill is a vendored copy. `UPSTREAM` in its directory records the source commit. Do not edit it in place; change it upstream and run `mise run skill-update`, then review the diff, since its scripts launch servers.
