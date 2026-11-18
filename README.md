# local-model-lab

A workbench for finding, running and tuning local models on one machine. Each model gets its own folder holding its weights, its engine and its caches. Git keeps the recipe and the measurements, never the downloads.

## Start

```bash
mise trust && mise run hardware   # print what whichllm detects here; do not save it
mise run init                     # measure memory and set this checkout's cap
mise run find                     # rank models for that machine
mise run new -- <slug>          # create models/<slug>/ for one of them
```

Then follow [AGENTS.md](AGENTS.md): it covers downloading, installing an engine, and the test suite every model goes through. `mise tasks` lists every command.

## One checkout, no machine profile

Do not copy or move a checkout from one machine to another. The memory cap is measured where you are and gitignored, engines are built for that hardware, and the downloads are tens of gigabytes that git deliberately ignores. On a new machine, clone the repo fresh, run `mise run hardware`, then `mise run init`.

`mise run hardware` prints what whichllm detects. That listing is not a file in this repo. To keep notes on a different machine, fork the repo and use the fork there.

What does travel through git: the pins in each `models/<slug>/mise.toml`, the configs, the results ledger and the experiment log. Those records do not name a machine.

## Upstream projects

| Project | What the lab uses it for |
|---|---|
| [inference-optimisation-skill](https://github.com/sybil-solutions/inference-optimisation-skill) | The tuning method and benchmark scripts. Copied into `.claude/skills/inference-optimisation/`; `UPSTREAM` there records the commit, and `mise run skill-update` refreshes it. |
| [whichllm](https://github.com/wschenk/whichllm) | Detects this machine and ranks models for it. `mise run hardware` prints the detection; `mise run find` ranks. Nothing is copied in. |
| [local-ai-registry](https://github.com/sybil-solutions/local-ai-registry) | Published recipes to start from. `mise run registry` clones it into `.registry/`, which git ignores. |

## Where things are

- [AGENTS.md](AGENTS.md): layout, workflow and the test suite.
- [docs/INDEX.md](docs/INDEX.md): the spec packs and the decision log.
