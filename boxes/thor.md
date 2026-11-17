# Box: thor

Hardware facts for this machine. Every `THEORY.md` on this box takes its bandwidth and compute numbers from here, so only measured values go in the "Measured" table.

## Inventory (observed 2026-11-17)

| | |
|---|---|
| Machine | NVIDIA Jetson AGX Thor Developer Kit |
| CPU | 14 cores, aarch64 |
| Memory | 122.8 GB, unified (CPU and GPU share it) |
| OS | L4T R38 rev 4.0, kernel 6.8.12-tegra |
| GPU driver / CUDA | 580.00 / CUDA 13.0 |
| Disk | 937 GB NVMe, about 700 GB free |
| Power | mains only, no battery (`require_ac` passes trivially) |
| Container runtime | Docker, cgroup v2 (`/sys/fs/cgroup/system.slice/docker-<id>.scope`) |
| sudo | passwordless |

## Measured

| Quantity | Value | How | Date |
|---|---:|---|---|
| Memory bandwidth (GB/s) | not measured | device copy, per `references/ceilings.md` | |
| Peak matmul (TFLOPS) | not measured | large GEMM, per `references/ceilings.md` | |

The 273 GB/s that `mise run find` prints is the spec-sheet figure. Do not put it in a `THEORY.md` as if it were measured.

## Memory cap

Measured, not chosen: `mise run init` writes it to `boxes/thor.env` as `LAB_MEM_CAP_GIB`. It is the memory available with no model loaded, minus a reserve of 5% of total (at least 4 GiB). Re-run `mise run init -- --force` after changing what else runs on this box.

## Things this box does that will fool you

- **Memory stays held after a server stops.** After stopping a server that held about 109 GB, `free` still showed 111 GB used with no process owning it; the NVIDIA driver keeps freed pages in its own pool. `sudo sysctl -w vm.drop_caches=3` returned it (118 GB free afterwards). Do this between a stop and the next launch, or the next server starts short of memory and its startup time and memory peak are wrong.
- **`nvidia-smi` reports per-process GPU memory here** (it listed the server at 108,866 MiB), so `mem.sh <container>` in its default mode sees the GPU side. It does not report a total: the `Memory-Usage` column says "Not Supported". Use `free` for the total.
- **The box is not idle by default.** A LibreChat stack (six containers, ports 3080 and 3000) and a desktop session are normally running. Note them in `PLAN.md`, or stop them, before a run you intend to compare with anything.

## Not checked yet

- Power mode and clocks under load (`nvpmodel`, `jetson_clocks`), and whether they stay fixed across runs.
- Thermal throttling during long soaks.
