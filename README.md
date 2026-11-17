# local-model-lab

A workbench for finding, running and tuning local models on one machine. Each model gets its own folder holding its weights, its engine and its caches. Git keeps the recipe and the measurements, never the downloads.

## Start

```bash
mise trust && mise run init     # once per machine: measures memory and sets the cap for model runs
mise run find                   # rank models that fit this machine
mise run new -- <slug>          # create models/<slug>/ for one of them
```

Then follow [AGENTS.md](AGENTS.md): it covers downloading, installing an engine, and the test suite every model goes through. `mise tasks` lists every command.

## One checkout per machine

Do not copy or move a checkout from one machine to another. The memory cap is measured on the machine, engines are built for its hardware, and the downloads are tens of gigabytes that git deliberately ignores. On a new machine, clone the repo fresh and run `mise run init`.

What does travel through git: the pins in each `models/<slug>/mise.toml`, the configs, the results ledger and the experiment log. That is enough to rebuild a model's folder on another machine and compare numbers.

## Upstream projects

| Project | What the lab uses it for |
|---|---|
| [inference-optimisation-skill](https://github.com/sybil-solutions/inference-optimisation-skill) | The tuning method and benchmark scripts. Copied into `.claude/skills/inference-optimisation/`; `UPSTREAM` there records the commit, and `mise run skill-update` refreshes it. |
| [whichllm](https://github.com/wschenk/whichllm) (branch `feature/jetson-agx-thor`) | Ranks models for the detected hardware. Run on demand by `mise run find`; nothing is copied in. |
| [local-ai-registry](https://github.com/sybil-solutions/local-ai-registry) | Published recipes to start from. `mise run registry` clones it into `.registry/`, which git ignores. |

## Where things are

- [AGENTS.md](AGENTS.md): layout, workflow and the test suite.
- [docs/INDEX.md](docs/INDEX.md): the spec packs and the decision log.
- `boxes/<hostname>.md`: what is known about each machine.
