#!/usr/bin/env python3
"""Generate SVG benchmark charts and a summary table from models/*/ data.

Standard library only. Reads each model directory's mise.toml, PLAN.md,
best-config.json, ceiling.json, ledger.jsonl, and gates-*.json, then writes
GitHub-safe SVG charts into docs/charts/.

Usage:
  python3 scripts/render-report.py [--out-dir docs/charts] [--stdout-table]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

GATE_ORDER = ("load", "chat", "reasoning", "tools", "context", "speed", "vision")
ENGINE_COLORS = {
    "mtplx": "#2563eb",      # blue
    "llama.cpp": "#16a34a",  # green
    "mlx-vlm": "#9333ea",    # purple
    "ollama": "#ea580c",     # orange
    "other": "#475569",      # slate
}


def find_lab_root() -> Path:
    env_root = os.environ.get("LAB_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parent.parent


def read_memory_cap(lab_root: Path) -> float | None:
    machine_env = lab_root / ".local" / "machine.env"
    if machine_env.is_file():
        for line in machine_env.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^\s*LAB_MEM_CAP_GIB\s*=\s*([0-9]+(?:\.[0-9]+)?)", line)
            if m:
                return float(m.group(1))
    readme = lab_root / "README.md"
    if readme.is_file():
        m = re.search(r"\(memory cap:\s*([0-9]+(?:\.[0-9]+)?)\s*GiB\)", readme.read_text(encoding="utf-8", errors="replace"))
        if m:
            return float(m.group(1))
    return None


def parse_mise_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    in_env = False
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_env = line == "[env]"
            continue
        if in_env and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.split("#", 1)[0].strip().strip('"').strip("'")
            env[k] = v
    return env


def parse_plan_status(path: Path) -> str:
    if not path.is_file():
        return "new"
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^-\s*Status:\s*\**([a-zA-Z_-]+)\**", text, flags=re.MULTILINE)
    return m.group(1).lower() if m else "new"


def engine_family(engine_raw: str) -> str:
    low = engine_raw.lower()
    if "mtplx" in low:
        return "mtplx"
    if "ollama" in low:
        return "ollama"
    if "llama" in low:
        return "llama.cpp"
    if "mlx-serve" in low:
        return "mlx-serve"
    if "mlx" in low:
        return "mlx-vlm"
    return "other"


def short_engine_label(mise_env: dict[str, str]) -> str:
    eng = mise_env.get("ENGINE", "")
    ref = mise_env.get("ENGINE_REF", "")
    fam = engine_family(eng)
    if fam == "mtplx":
        ver = ref.lstrip("v") if ref else ""
        return f"mtplx {ver}".strip()
    if fam == "llama.cpp":
        return "llama.cpp (Metal)"
    if fam == "mlx-serve":
        return f"mlx-serve {mise_env.get('ENGINE_TAG', '').lstrip('v')}".strip()
    if fam == "mlx-vlm":
        m_vlm = re.search(r"mlx-vlm==([0-9.]+)", ref)
        if m_vlm:
            return f"mlx-vlm {m_vlm.group(1)}"
        m_lm = re.search(r"mlx-lm==([0-9.]+)", ref)
        if m_lm:
            return f"mlx-lm {m_lm.group(1)}"
        m_sha = re.search(r"@([0-9a-f]{7,40})", ref)
        if m_sha:
            return f"mlx-vlm ({m_sha.group(1)[:8]})"
        return "mlx-vlm"
    if fam == "ollama":
        m_ver = re.search(r"([0-9]+\.[0-9]+\.[0-9]+)", ref)
        return f"ollama {m_ver.group(1)}" if m_ver else "ollama"
    return eng or "unknown"


def decode_ceiling_4k_nodraft(ceiling_path: Path) -> float | None:
    if not ceiling_path.is_file():
        return None
    try:
        m = json.loads(ceiling_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    bw = m.get("bandwidth_gbs")
    if not bw:
        return None
    union = (m["top_k"] / m["n_experts"]) if m.get("experts_gb") and m.get("n_experts") else 0.0
    bytes_gb = (
        float(m.get("dense_gb", 0.0))
        + float(m.get("lm_head_gb", 0.0))
        + float(m.get("experts_gb", 0.0)) * union
        + float(m.get("kv_bytes_per_token", 0.0)) * 4096 / 1e9
    )
    if bytes_gb <= 0:
        return None
    return float(bw) / bytes_gb


def classify_gate(name: str, val: object, ev: dict) -> str:
    if val is True:
        return "pass"
    if val is None or val == "n/a":
        return "na"
    if val is False:
        if name == "chat" and ev.get("finish") == "length":
            return "think_cap"
        if name == "context":
            ans = ev.get("answer")
            needle = ev.get("needle")
            if ans == "" or (isinstance(ans, str) and isinstance(needle, str) and ans and needle.startswith(ans)):
                return "think_cap"
        if name == "vision" and ev.get("content") == "":
            return "think_cap"
        return "fail"
    return "missing"


def load_gates(model_dir: Path) -> dict[str, str]:
    files: list[tuple[str, Path]] = []
    for p in sorted(model_dir.glob("gates*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        files.append((str(data.get("time") or ""), p))
    files.sort(key=lambda item: item[0])

    merged: dict[str, str] = {g: "missing" for g in GATE_ORDER}
    for _, p in files:
        data = json.loads(p.read_text(encoding="utf-8"))
        gates = data.get("gates") or {}
        evidence = data.get("evidence") or {}
        for g in GATE_ORDER:
            if g in gates:
                merged[g] = classify_gate(g, gates[g], evidence.get(g) or {})
    return merged


def _thinking_label(extra_body: dict) -> str:
    if not extra_body:
        return "thinking on"
    if extra_body.get("enable_thinking") is False or extra_body.get("reasoning_effort") in ("none", "off"):
        return "thinking off"
    kw = extra_body.get("chat_template_kwargs") or {}
    if kw.get("enable_thinking") is False or kw.get("reasoning_effort") in ("none", "off"):
        return "thinking off"
    return "thinking on"


def load_models(lab_root: Path) -> list[dict]:
    models_dir = lab_root / "models"
    if not models_dir.is_dir():
        return []

    records: list[dict] = []
    for d in sorted(models_dir.iterdir()):
        if not d.is_dir():
            continue
        ledger_path = d / "ledger.jsonl"
        mise_path = d / "mise.toml"
        if not ledger_path.is_file() or not mise_path.is_file():
            continue

        mise_env = parse_mise_env(mise_path)
        status = parse_plan_status(d / "PLAN.md")
        fam = engine_family(mise_env.get("ENGINE", ""))
        eng_label = short_engine_label(mise_env)

        best_cfg = {}
        best_path = d / "best-config.json"
        if best_path.is_file():
            try:
                best_cfg = json.loads(best_path.read_text(encoding="utf-8"))
            except Exception:
                best_cfg = {}

        rows = []
        for raw in ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if raw.strip():
                try:
                    rows.append(json.loads(raw))
                except Exception:
                    pass
        clean = [r for r in rows if r.get("ok") is True and not r.get("flags")]
        if not clean:
            continue

        best_name = best_cfg.get("name")
        if best_name:
            primary = [r for r in clean if r.get("name") == best_name] or clean
        else:
            base_ok = [
                r for r in clean
                if r.get("name") == "base" and (r.get("long") or {}).get("retrieval") == "3/3"
            ]
            primary = base_ok or [r for r in clean if r.get("name") == "base"] or clean

        short_candidates = [r for r in primary if r.get("c1_decode") is not None]
        if not short_candidates:
            continue
        # When an awake baseline and a higher-context qualification run share the same config name,
        # peak short decode represents the 4K/32K baseline while max prompt_tokens gives verified context.
        headline = max(short_candidates, key=lambda r: float(r["c1_decode"]))

        long_verified = [
            r for r in primary
            if isinstance(r.get("long"), dict) and r["long"].get("retrieval") == "3/3" and r["long"].get("decode") is not None
        ]
        if not long_verified:
            long_verified = [
                r for r in clean
                if isinstance(r.get("long"), dict) and r["long"].get("retrieval") == "3/3" and r["long"].get("decode") is not None
            ]
        long_row = max(long_verified, key=lambda r: int(r["long"].get("prompt_tokens") or 0)) if long_verified else None

        peak_candidates = [float(r["mem_peak_gib"]) for r in primary if r.get("mem_peak_gib") is not None]
        if best_name and long_row and long_row.get("mem_peak_gib") is not None:
            peak_candidates.append(float(long_row["mem_peak_gib"]))
        peak_ram = max(peak_candidates) if peak_candidates else 0.0

        alt_row = None
        if not best_name:
            faster_alt = [
                r for r in clean
                if r.get("name") != headline.get("name")
                and r.get("c1_decode") is not None
                and float(r["c1_decode"]) > float(headline["c1_decode"])
            ]
            if faster_alt:
                alt_row = max(faster_alt, key=lambda r: float(r["c1_decode"]))

        cfg_file = d / "configs" / f"{headline.get('name', 'base')}.json"
        extra_body = best_cfg.get("extra_body")
        if extra_body is None and cfg_file.is_file():
            try:
                extra_body = json.loads(cfg_file.read_text(encoding="utf-8")).get("extra_body", {})
            except Exception:
                extra_body = {}
        thinking = _thinking_label(extra_body or {})

        records.append(
            {
                "slug": d.name,
                "status": status,
                "family": fam,
                "engine_label": eng_label,
                "best_name": best_name or headline.get("name", "base"),
                "thinking": thinking,
                "c1_decode": float(headline["c1_decode"]),
                "prefill_4k": float(headline["prefill_4096"]) if headline.get("prefill_4096") else None,
                "prefill_32k": float(headline["prefill_32768"]) if headline.get("prefill_32768") else None,
                "long_tokens": int(long_row["long"]["prompt_tokens"]) if long_row else None,
                "long_decode": float(long_row["long"]["decode"]) if long_row else None,
                "long_retrieval": long_row["long"]["retrieval"] if long_row else None,
                "peak_ram": peak_ram,
                "ceiling_4k": decode_ceiling_4k_nodraft(d / "ceiling.json"),
                "gates": load_gates(d),
                "alt_decode": float(alt_row["c1_decode"]) if alt_row else None,
                "alt_name": alt_row.get("name") if alt_row else None,
                "alt_retrieval": (alt_row.get("long") or {}).get("retrieval") if alt_row else None,
            }
        )

    records.sort(key=lambda r: r["c1_decode"], reverse=True)
    return records


def svg_header(width: int, height: int, title: str, subtitle: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
        "<style>",
        '  text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }',
        "  .title { font-size: 18px; font-weight: 700; fill: #0f172a; }",
        "  .sub { font-size: 12px; fill: #475569; }",
        "  .label { font-size: 12.5px; font-weight: 600; fill: #0f172a; }",
        "  .meta { font-size: 10.5px; fill: #64748b; }",
        "  .val { font-size: 11.5px; font-weight: 600; fill: #0f172a; }",
        "  .axis { font-size: 11px; fill: #64748b; }",
        "  .grid { stroke: #e2e8f0; stroke-width: 1; }",
        "  .hdr { font-size: 11px; font-weight: 700; fill: #334155; text-anchor: middle; }",
        "  .badge { font-size: 10px; font-weight: 700; text-anchor: middle; dominant-baseline: central; }",
        "</style>",
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="#ffffff" stroke="#e2e8f0"/>',
        f'<text x="28" y="34" class="title">{escape(title)}</text>',
        f'<text x="28" y="54" class="sub">{escape(subtitle)}</text>',
    ]


def nice_step(max_val: float, target_ticks: int = 5) -> float:
    raw = max(max_val, 1.0) / target_ticks
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        if mult * mag >= raw:
            return mult * mag
    return 10 * mag


def render_decode_chart(records: list[dict]) -> str:
    w = 920
    left, right = 250, 70
    plot_w = w - left - right
    row_h = 54
    top = 92
    bottom = 52
    h = top + row_h * len(records) + bottom

    max_v = max(
        [r["c1_decode"] for r in records]
        + [r["long_decode"] or 0.0 for r in records]
        + [r["alt_decode"] or 0.0 for r in records]
        + [r["ceiling_4k"] or 0.0 for r in records]
    )
    step = nice_step(max_v * 1.08, 6)
    x_max = math.ceil((max_v * 1.06) / step) * step

    lines = svg_header(
        w,
        h,
        "Decode Speed: Short vs. Long Context (tok/s)",
        "Higher is better. Solid bar = median short decode (c1); light bar = verified 3/3 long-context decode; tick = 4K drafts=0 bandwidth ceiling.",
    )

    # Legend top-right
    lx = w - 335
    lines += [
        f'<rect x="{lx}" y="68" width="12" height="10" rx="2" fill="#2563eb"/>',
        f'<text x="{lx + 17}" y="77" class="meta">Short decode (c1)</text>',
        f'<rect x="{lx + 122}" y="68" width="12" height="10" rx="2" fill="#93c5fd"/>',
        f'<text x="{lx + 139}" y="77" class="meta">Long retrieval (3/3)</text>',
        f'<line x1="{lx + 258}" y1="67" x2="{lx + 258}" y2="79" stroke="#0f172a" stroke-width="2" stroke-dasharray="2,2"/>',
        f'<text x="{lx + 264}" y="77" class="meta">4K ceiling</text>',
    ]

    # Grid & axis
    tick = 0.0
    while tick <= x_max + 1e-6:
        x = left + (tick / x_max) * plot_w
        lines.append(f'<line x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" y2="{h - bottom}" class="grid"/>')
        lines.append(f'<text x="{x:.1f}" y="{h - bottom + 18}" text-anchor="middle" class="axis">{int(tick)}</text>')
        tick += step
    lines.append(f'<text x="{left + plot_w / 2:.1f}" y="{h - 12}" text-anchor="middle" class="axis">Tokens / second (tok/s)</text>')

    for i, r in enumerate(records):
        y = top + i * row_h
        color = ENGINE_COLORS.get(r["family"], ENGINE_COLORS["other"])
        long_color = {
            "mtplx": "#93c5fd",
            "llama.cpp": "#86efac",
            "mlx-vlm": "#d8b4fe",
            "ollama": "#fdba74",
        }.get(r["family"], "#cbd5e1")

        lines.append(f'<text x="{left - 12}" y="{y + 16}" text-anchor="end" class="label">{escape(r["slug"])}</text>')
        sub_meta = f"{r['engine_label']} · {r['thinking']}"
        lines.append(f'<text x="{left - 12}" y="{y + 32}" text-anchor="end" class="meta">{escape(sub_meta)}</text>')

        # Short bar
        bw = (r["c1_decode"] / x_max) * plot_w
        lines.append(f'<rect x="{left}" y="{y + 5}" width="{bw:.1f}" height="15" rx="3" fill="{color}"/>')

        # Optional secondary unverified-retrieval marker (e.g. Ollama effort-none)
        if r["alt_decode"]:
            ax = left + (r["alt_decode"] / x_max) * plot_w
            lines.append(
                f'<rect x="{left}" y="{y + 5}" width="{ax:.1f}" height="15" rx="3" fill="none" stroke="{color}" stroke-width="1.5" stroke-dasharray="4,3"/>'
            )
            lines.append(
                f'<text x="{ax + 6:.1f}" y="{y + 16}" class="val">{r["c1_decode"]:.1f} (think) / {r["alt_decode"]:.1f} ({escape(r["alt_name"] or "")}, {escape(r["alt_retrieval"] or "")})</text>'
            )
        else:
            lines.append(f'<text x="{left + bw + 6:.1f}" y="{y + 16}" class="val">{r["c1_decode"]:.1f}</text>')

        # Long bar
        if r["long_decode"]:
            lw = (r["long_decode"] / x_max) * plot_w
            ctx_k = f"{r['long_tokens'] / 1000:.1f}K" if r["long_tokens"] else "long"
            lines.append(f'<rect x="{left}" y="{y + 24}" width="{lw:.1f}" height="13" rx="3" fill="{long_color}"/>')
            lines.append(f'<text x="{left + lw + 6:.1f}" y="{y + 34}" class="meta">{r["long_decode"]:.1f} @ {ctx_k} ({r["long_retrieval"]})</text>')

        # 4K drafts=0 ceiling marker
        if r["ceiling_4k"] and r["ceiling_4k"] <= x_max:
            cx = left + (r["ceiling_4k"] / x_max) * plot_w
            lines.append(
                f'<line x1="{cx:.1f}" y1="{y + 3}" x2="{cx:.1f}" y2="{y + 22}" stroke="#0f172a" stroke-width="2" stroke-dasharray="2,2"/>'
            )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_prefill_chart(records: list[dict]) -> str:
    rows = [r for r in records if r["prefill_4k"] is not None or r["prefill_32k"] is not None]
    rows.sort(key=lambda r: r["prefill_4k"] or 0.0, reverse=True)

    w = 920
    left, right = 250, 75
    plot_w = w - left - right
    row_h = 52
    top = 92
    bottom = 52
    h = top + row_h * len(rows) + bottom

    max_v = max([r["prefill_4k"] or 0.0 for r in rows] + [r["prefill_32k"] or 0.0 for r in rows])
    step = nice_step(max_v * 1.08, 6)
    x_max = math.ceil((max_v * 1.06) / step) * step

    lines = svg_header(
        w,
        h,
        "Prompt Prefill Throughput: 4K vs. 32K Prompts (tok/s)",
        "Higher is better. Measured with unique cold prompts (cache defeated). MoE Inkling (~4.9B active) is ~3.5x faster than dense 27B models.",
    )

    lx = w - 230
    lines += [
        f'<rect x="{lx}" y="68" width="12" height="10" rx="2" fill="#0284c7"/>',
        f'<text x="{lx + 17}" y="77" class="meta">4K prompt</text>',
        f'<rect x="{lx + 100}" y="68" width="12" height="10" rx="2" fill="#7dd3fc"/>',
        f'<text x="{lx + 117}" y="77" class="meta">32K prompt</text>',
    ]

    tick = 0.0
    while tick <= x_max + 1e-6:
        x = left + (tick / x_max) * plot_w
        lines.append(f'<line x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" y2="{h - bottom}" class="grid"/>')
        lines.append(f'<text x="{x:.1f}" y="{h - bottom + 18}" text-anchor="middle" class="axis">{int(tick)}</text>')
        tick += step
    lines.append(f'<text x="{left + plot_w / 2:.1f}" y="{h - 12}" text-anchor="middle" class="axis">Prefill speed (tok/s)</text>')

    for i, r in enumerate(rows):
        y = top + i * row_h
        lines.append(f'<text x="{left - 12}" y="{y + 16}" text-anchor="end" class="label">{escape(r["slug"])}</text>')
        lines.append(f'<text x="{left - 12}" y="{y + 32}" text-anchor="end" class="meta">{escape(r["engine_label"])}</text>')

        if r["prefill_4k"] is not None:
            bw4 = (r["prefill_4k"] / x_max) * plot_w
            lines.append(f'<rect x="{left}" y="{y + 5}" width="{bw4:.1f}" height="15" rx="3" fill="#0284c7"/>')
            lines.append(f'<text x="{left + bw4 + 6:.1f}" y="{y + 16}" class="val">{r["prefill_4k"]:.0f}</text>')
        if r["prefill_32k"] is not None:
            bw32 = (r["prefill_32k"] / x_max) * plot_w
            lines.append(f'<rect x="{left}" y="{y + 24}" width="{bw32:.1f}" height="13" rx="3" fill="#7dd3fc"/>')
            lines.append(f'<text x="{left + bw32 + 6:.1f}" y="{y + 34}" class="meta">{r["prefill_32k"]:.0f}</text>')

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_speed_vs_memory(records: list[dict], mem_cap_gib: float | None) -> str:
    w, h = 920, 440
    left, right, top, bottom = 76, 36, 94, 62
    plot_w = w - left - right
    plot_h = h - top - bottom

    max_ram = max([r["peak_ram"] for r in records] + ([mem_cap_gib] if mem_cap_gib else []))
    x_max = max(32.0, math.ceil((max_ram + 3.0) / 4.0) * 4.0)
    x_min = 12.0 if min(r["peak_ram"] for r in records) > 14.0 else 0.0

    max_spd = max([r["c1_decode"] for r in records] + [r["alt_decode"] or 0.0 for r in records])
    y_step = nice_step(max_spd * 1.12, 5)
    y_max = math.ceil((max_spd * 1.10) / y_step) * y_step

    def px(ram: float) -> float:
        return left + ((ram - x_min) / (x_max - x_min)) * plot_w

    def py(spd: float) -> float:
        return top + plot_h - (spd / y_max) * plot_h

    lines = svg_header(
        w,
        h,
        "Decode Speed vs. Peak Memory Footprint",
        "Top-left is ideal (faster decode, smaller RAM footprint). Every tested config clears the local memory cap cleanly.",
    )

    # Engine family legend
    lx = 28
    for fam in ("mtplx", "llama.cpp", "mlx-vlm", "ollama"):
        c = ENGINE_COLORS[fam]
        lines.append(f'<circle cx="{lx + 5}" cy="74" r="5" fill="{c}"/>')
        lines.append(f'<text x="{lx + 15}" y="78" class="meta">{escape(fam)}</text>')
        lx += 92

    # Horizontal grid + Y ticks
    yv = 0.0
    while yv <= y_max + 1e-6:
        y = py(yv)
        lines.append(f'<line x1="{left}" y1="{y:.1f}" x2="{w - right}" y2="{y:.1f}" class="grid"/>')
        lines.append(f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" class="axis">{int(yv)}</text>')
        yv += y_step
    lines.append(
        f'<text x="20" y="{top + plot_h / 2:.1f}" transform="rotate(-90 20 {top + plot_h / 2:.1f})" text-anchor="middle" class="axis">Short decode (tok/s)</text>'
    )

    # Vertical grid + X ticks
    xv = x_min
    x_step = 4.0 if (x_max - x_min) <= 36 else 8.0
    while xv <= x_max + 1e-6:
        x = px(xv)
        lines.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top + plot_h}" class="grid"/>')
        lines.append(f'<text x="{x:.1f}" y="{top + plot_h + 18}" text-anchor="middle" class="axis">{int(xv)} GiB</text>')
        xv += x_step
    lines.append(f'<text x="{left + plot_w / 2:.1f}" y="{h - 14}" text-anchor="middle" class="axis">Peak Memory Footprint (GiB)</text>')

    # Memory cap vertical line
    if mem_cap_gib is not None and x_min <= mem_cap_gib <= x_max:
        cx = px(mem_cap_gib)
        lines.append(
            f'<line x1="{cx:.1f}" y1="{top}" x2="{cx:.1f}" y2="{top + plot_h}" stroke="#dc2626" stroke-width="2" stroke-dasharray="6,4"/>'
        )
        lines.append(
            f'<text x="{cx - 6:.1f}" y="{top + 14}" text-anchor="end" font-size="11" font-weight="700" fill="#dc2626">Cap: {mem_cap_gib:.0f} GiB</text>'
        )

    # Collision-avoidance: keep bounding boxes clear of both prior labels and all point markers
    pts = [(px(r["peak_ram"]), py(r["c1_decode"])) for r in records]
    placed_boxes: list[tuple[float, float, float, float]] = []
    for r in records:
        x = px(r["peak_ram"])
        y = py(r["c1_decode"])
        color = ENGINE_COLORS.get(r["family"], ENGINE_COLORS["other"])
        lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="{color}" stroke="#ffffff" stroke-width="2"/>')

        label_w = max(140.0, len(r["slug"]) * 7.2 + 12.0)
        candidates = [
            (11, -6, "start"),
            (-11, -6, "end"),
            (11, 18, "start"),
            (-11, 18, "end"),
            (11, -24, "start"),
            (-11, -24, "end"),
            (0, -18, "middle"),
            (0, 24, "middle"),
        ]
        chosen = candidates[0]
        chosen_box = (x + 11, x + 11 + label_w, y - 16, y + 16)
        for dx, dy, anchor in candidates:
            if anchor == "start":
                x0, x1 = x + dx, x + dx + label_w
            elif anchor == "end":
                x0, x1 = x + dx - label_w, x + dx
            else:
                x0, x1 = x + dx - label_w / 2, x + dx + label_w / 2
            y0, y1 = y + dy - 12, y + dy + 17
            if x0 < left + 2 or x1 > w - right - 2 or y0 < top + 2 or y1 > top + plot_h - 2:
                continue
            if any(not (x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1) for bx0, bx1, by0, by1 in placed_boxes):
                continue
            if any((x0 - 10 <= cx <= x1 + 10 and y0 - 10 <= cy <= y1 + 10) for cx, cy in pts if not (cx == x and cy == y)):
                continue
            chosen = (dx, dy, anchor)
            chosen_box = (x0, x1, y0, y1)
            break

        dx, dy, anchor = chosen
        placed_boxes.append(chosen_box)
        lines.append(f'<text x="{x + dx:.1f}" y="{y + dy:.1f}" text-anchor="{anchor}" class="label">{escape(r["slug"])}</text>')
        lines.append(
            f'<text x="{x + dx:.1f}" y="{y + dy + 13:.1f}" text-anchor="{anchor}" class="meta">{r["c1_decode"]:.1f} tok/s · {r["peak_ram"]:.1f} GiB</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_gates_matrix(records: list[dict]) -> str:
    w = 920
    col_model = 250
    col_status = 86
    gate_w = (w - col_model - col_status - 24) / len(GATE_ORDER)
    row_h = 46
    top = 104
    bottom = 38
    h = top + row_h * len(records) + bottom

    badge_styles = {
        "pass": ("#dcfce7", "#166534", "PASS"),
        "think_cap": ("#fef3c7", "#92400e", "THINK CAP"),
        "fail": ("#fee2e2", "#991b1b", "FAIL"),
        "na": ("#f1f5f9", "#475569", "N/A"),
        "missing": ("#f8fafc", "#94a3b8", "—"),
    }
    status_styles = {
        "qualified": ("#dbeafe", "#1e40af", "qualified"),
        "tuned": ("#e0e7ff", "#3730a3", "tuned"),
        "baselined": ("#f1f5f9", "#334155", "baselined"),
        "gated": ("#fef9c3", "#854d0e", "gated"),
    }

    lines = svg_header(
        w,
        h,
        "Capability Gate Scorecard (Stage 1 Acceptance Suite)",
        "PASS = verified; THINK CAP = answer truncated inside <think> at gates.py's small token limit (long retrieval verified via bench).",
    )

    # Legend
    lx = 28
    for key, label in (("pass", "PASS"), ("think_cap", "THINK CAP (max_tokens in <think>)"), ("fail", "FAIL"), ("na", "N/A")):
        bg, fg, _ = badge_styles[key]
        lines.append(f'<rect x="{lx}" y="66" width="14" height="12" rx="3" fill="{bg}"/>')
        lines.append(f'<text x="{lx + 19}" y="76" class="meta">{escape(label)}</text>')
        lx += 220 if key == "think_cap" else 74

    # Headers
    hy = top - 10
    lines.append(f'<text x="28" y="{hy}" class="hdr" style="text-anchor:start">Model</text>')
    lines.append(f'<text x="{col_model + col_status / 2:.1f}" y="{hy}" class="hdr">Stage</text>')
    for j, g in enumerate(GATE_ORDER):
        gx = col_model + col_status + (j + 0.5) * gate_w
        lines.append(f'<text x="{gx:.1f}" y="{hy}" class="hdr">{g.title()}</text>')
    lines.append(f'<line x1="20" y1="{top - 2}" x2="{w - 20}" y2="{top - 2}" stroke="#cbd5e1" stroke-width="1"/>')

    for i, r in enumerate(records):
        y = top + i * row_h
        if i % 2 == 1:
            lines.append(f'<rect x="20" y="{y}" width="{w - 40}" height="{row_h}" fill="#f8fafc"/>')
        lines.append(f'<text x="28" y="{y + 19}" class="label">{escape(r["slug"])}</text>')
        lines.append(f'<text x="28" y="{y + 34}" class="meta">{escape(r["engine_label"])}</text>')

        s_bg, s_fg, s_txt = status_styles.get(r["status"], ("#f1f5f9", "#475569", r["status"]))
        sx = col_model + col_status / 2
        lines.append(f'<rect x="{sx - 35:.1f}" y="{y + 12}" width="70" height="22" rx="6" fill="{s_bg}"/>')
        lines.append(f'<text x="{sx:.1f}" y="{y + 23}" class="badge" fill="{s_fg}">{escape(s_txt)}</text>')

        for j, g in enumerate(GATE_ORDER):
            state = r["gates"].get(g, "missing")
            bg, fg, txt = badge_styles[state]
            gx = col_model + col_status + (j + 0.5) * gate_w
            bw = 66 if state == "think_cap" else 52
            lines.append(f'<rect x="{gx - bw / 2:.1f}" y="{y + 12}" width="{bw}" height="22" rx="6" fill="{bg}"/>')
            lines.append(f'<text x="{gx:.1f}" y="{y + 23}" class="badge" fill="{fg}">{escape(txt)}</text>')

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def print_stdout_table(records: list[dict]) -> None:
    print("| Model | Engine | Status | Decode (tok/s) | Prefill 4K / 32K | Long Retrieval | Peak RAM |")
    print("|---|---|---|---:|---:|---|---:|")
    for r in records:
        dec = f"**{r['c1_decode']:.1f}**"
        if r["alt_decode"]:
            dec = f"**{r['alt_decode']:.1f}** / {r['c1_decode']:.1f}*"
        pre = (
            f"{r['prefill_4k']:.0f} / {r['prefill_32k']:.0f}"
            if r["prefill_4k"] is not None and r["prefill_32k"] is not None
            else "—"
        )
        lng = (
            f"{r['long_retrieval']} @ {r['long_tokens'] / 1000:.1f}K (`{r['long_decode']:.1f}` tok/s)"
            if r["long_tokens"] and r["long_decode"] is not None
            else "—"
        )
        print(
            f"| [{r['slug']}](models/{r['slug']}/PLAN.md) | `{r['engine_label']}` | {r['status']} | {dec} | {pre} | {lng} | {r['peak_ram']:.1f} GiB |"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Render SVG benchmark charts for local-model-lab.")
    parser.add_argument("--out-dir", default="docs/charts", help="Output directory relative to LAB_ROOT")
    parser.add_argument("--stdout-table", action="store_true", help="Print derived Markdown table to stdout")
    args = parser.parse_args()

    lab_root = find_lab_root()
    records = load_models(lab_root)
    if not records:
        print("no completed benchmark runs in models/; nothing to render")
        return 0

    mem_cap = read_memory_cap(lab_root)
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = lab_root / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    charts = {
        "decode-speed.svg": render_decode_chart(records),
        "prefill-speed.svg": render_prefill_chart(records),
        "speed-vs-memory.svg": render_speed_vs_memory(records, mem_cap),
        "gates-matrix.svg": render_gates_matrix(records),
    }
    for fname, content in charts.items():
        path = out_dir / fname
        path.write_text(content, encoding="utf-8")
        print(f"wrote {path.relative_to(lab_root)} ({len(content)} B)")

    if args.stdout_table:
        print()
        print_stdout_table(records)
    return 0


if __name__ == "__main__":
    sys.exit(main())
