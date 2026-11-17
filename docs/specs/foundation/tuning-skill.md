---
kind: spec
id: tuning-skill
title: Vendored inference-optimisation skill
layer: foundation
version: 1
---

## Intent

The lab tunes models by following the `inference-optimisation` skill, so the skill ships inside the repo where any agent working in a checkout finds the same copy, and the copy can be traced to and refreshed from its upstream source.

## Acceptance Criteria

- **[skill-present-with-provenance]**: A fresh checkout contains the skill's procedure, references and harness scripts under `.claude/skills/inference-optimisation/`, with an `UPSTREAM` file naming the source repository and the commit the copy was taken from.
- **[skill-update-refreshes-copy]**: `mise run skill-update` replaces the copy with the current upstream version, rewrites `UPSTREAM` to that commit, and lists the changed files.
- **[skill-reachable-by-any-agent]**: A Claude Code session started in the repo lists `inference-optimisation` among its skills, and `AGENTS.md` tells other agents the path of the skill's `SKILL.md` to read before tuning.

## Implementation Notes

- The copy is `skills/inference-optimisation` from `https://github.com/sybil-solutions/inference-optimisation-skill`, plus that repository's `LICENSE`.
- `LAB_SKILL` (root `mise.toml`) is the path every task uses to reach the harness scripts.
- The skill's scripts launch servers and run on the GPU, so an update is reviewed as a diff before it is committed.
- Upstream's own `.gitignore` ignores `ledger.jsonl`; the lab tracks it as evidence.

## Verification

```bash
ls .claude/skills/inference-optimisation/{SKILL.md,UPSTREAM,scripts,references}
git ls-remote https://github.com/sybil-solutions/inference-optimisation-skill HEAD   # compare with UPSTREAM commit
grep -n 'inference-optimisation/SKILL.md' AGENTS.md
# skill-update: run in a scratch copy of the repo, then check UPSTREAM and `git status --short .claude/skills`
```

## Open Callouts

- `mise run skill-update` has not been run since it was written; the current copy was placed by hand from commit `fda968e`.
