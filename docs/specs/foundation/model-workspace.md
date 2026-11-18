---
kind: spec
id: model-workspace
title: Self-contained model directories
layer: foundation
version: 3
---

## Intent

Each model being tried gets one directory that holds everything it needs: the weights, the engine that runs it, and every cache and log it produces. Git keeps the recipe for that directory and the evidence gathered in it, never the payload, so the repo can be checked out on any box and a model can be removed by deleting its directory.

## Invariants

- **[payload-stays-in-model-directory]** (*NEVER*): Fetching a model's weights or installing its engine through the lab's tasks adds files to a shared location in the operator's home directory (such as `~/.cache`) instead of to `models/<slug>/`.
- **[payload-never-tracked]** (*NEVER*): Weights, engine files, caches or logs under `models/<slug>/` are offered by git as files to add.

## Acceptance Criteria

- **[new-creates-model-directory]**: `mise run new -- <slug>` creates `models/<slug>/` containing a pins file, an experiment log and a ceilings document stamped with the slug and the date, an empty ledger and a `configs/` directory; it refuses a slug that already exists or is not lowercase. The created files do not name a machine.
- **[fetch-requires-pinned-revision]**: `mise run fetch` in a model directory downloads nothing and exits non-zero unless the pins file names a weights repository and a full 40-character commit revision; a branch name such as `main` or a shortened hash is rejected.
- **[pins-are-the-tracked-record]**: After a fetch, `git status` in the repo shows the model's pins file, log, ceilings document, configs and ledger as the only files to add for that model.

## Implementation Notes

- A model directory's `mise.toml` redirects `HF_HOME`, `HF_HUB_CACHE`, `XDG_CACHE_HOME`, `UV_CACHE_DIR`, `PIP_CACHE_DIR`, `TORCH_HOME`, `TRITON_CACHE_DIR`, `NUMBA_CACHE_DIR` and `CUDA_CACHE_PATH` to `./cache`. An engine with its own cache variable needs that variable added there.
- Weights are fetched with `uvx --from huggingface_hub hf download <repo> --revision <rev> --local-dir ./weights`; `--local-dir` is what keeps them out of the hub cache.
- `whichllm run` and `whichllm bench` download into a shared cache, so the lab uses `whichllm` to detect hardware and to rank only. Its detection is not written into the repo (D-8).
- A new model directory's `mise.toml` must be trusted (`mise trust`) before its tasks and environment apply; `scripts/new-model` does this.
- Docker image layers cannot live in the model directory (D-4): pin the image by digest, mount `./weights` read-only and `./cache` over the container's cache directory.
- Gated repositories need `HF_TOKEN`, which goes in an ignored `mise.local.toml`.

## Verification

```bash
# new-creates-model-directory, fetch-requires-pinned-revision (no download happens)
mise run new -- zz-verify && cd models/zz-verify && ls -A
mise run fetch; echo "exit=$?"            # expect non-zero: pins not set
cd ../.. && mise run new -- zz-verify; echo "exit=$?"   # expect non-zero: exists
mise run new -- Bad_Slug; echo "exit=$?"                 # expect non-zero

# payload-stays-in-model-directory, payload-never-tracked, pins-are-the-tracked-record
# set WEIGHTS_REPO=hf-internal-testing/tiny-random-gpt2 and WEIGHTS_REV to its commit in models/zz-verify/mise.toml
before=$(du -s ~/.cache/huggingface | cut -f1)
(cd models/zz-verify && mise run fetch && mise run size)
after=$(du -s ~/.cache/huggingface | cut -f1); echo "$before $after"   # expect equal
git status --short models/zz-verify                                     # expect only recipe files
git check-ignore -v models/zz-verify/weights models/zz-verify/cache
rm -rf models/zz-verify
```

## Open Callouts

- No engine has been installed through a `setup` task yet, so **[payload-stays-in-model-directory]** has been observed for weights only.
