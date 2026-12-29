#!/usr/bin/env python3
"""The six gates from AGENTS.md, run against an OpenAI-compatible server. Standard library only.

  python3 scripts/gates.py --base-url http://127.0.0.1:8090 --model my-model --ctx 32768 \
      --out models/<slug>/gates.json [--min-tps 15] [--no-thinking] [--vision] [--tag base] \
      [--only speed,context]

Gates: load, chat, reasoning, tools, context, speed (+ vision when asked).
Each gate records its evidence, so a failure can be read without rerunning it. Exit code is 0
only when every gate that applies passes; the JSON is written either way. `--only` runs a subset
and says so in the result, so a partial re-check can never be mistaken for a full pass.

`--no-thinking` marks the reasoning gate n/a for a model with no thinking mode, and `--vision`
adds the optional vision gate. The server is left as it was found: this script starts nothing.
"""
import argparse
import json
import os
import random
import re
import secrets
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib

UA = {"Content-Type": "application/json", "User-Agent": "local-model-lab/gates"}
GATES = ["load", "chat", "reasoning", "tools", "context", "speed"]


def call(base, path, body=None, timeout=3600, key=None):
    headers = dict(UA)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return (json.loads(raw) if raw else {}), time.monotonic() - t0


def chat(base, model, messages, key=None, **kw):
    body = {"model": model, "messages": messages, "temperature": 0.6, **kw}
    out, secs = call(base, "/v1/chat/completions", body, key=key)
    choice = (out.get("choices") or [{}])[0]
    usage = dict(out.get("usage") or {})
    if (out.get("timings") or {}).get("peak_memory"):  # mlx-vlm reports the allocator peak, decimal GB
        usage["peak_memory_gb"] = out["timings"]["peak_memory"]
    return choice, usage, secs


def token_count(base, text, key=None):
    """Prompt tokens from the server's own tokenizer when it exposes one; else a stated estimate."""
    for path, body in (("/v1/token/encode", {"text": text}), ("/tokenize", {"prompt": text}),
                       ("/v1/tokenize", {"prompt": text}), ("/tokenize", {"content": text})):
        try:
            out, _ = call(base, path, body, timeout=120, key=key)
            n = int(out.get("length") or out.get("count") or len(out.get("tokens") or []))
            if n or not text:
                return n, "tokenizer"
        except Exception:
            continue
    return len(text) // 4, "estimate"


def stream_rate(base, model, prompt, key=None, window=20.0, reasoning_effort=None):
    """Decode tok/s from the server's own accounting, not from counting streamed chunks.

    With speculative decoding one streamed chunk can carry several accepted tokens, so a chunk count
    undercounts badly (measured on this model: 17.4 chunks/s against the server's own 33.9 tok/s for
    the same steps). `usage.completion_tokens` and the server's `timings` block are the authority;
    chunks are used only to find the first token, and as a fallback for servers that report no usage.
    """
    # thinking off: the speed gate measures decode, and a thinking model would stream its reasoning first
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.8,
            "enable_thinking": False,
            "stream": True, "stream_options": {"include_usage": True}, "max_tokens": 1024}
    if reasoning_effort:
        del body["enable_thinking"]
        body["reasoning_effort"] = reasoning_effort
    headers = dict(UA)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(), headers=headers)
    t0 = time.monotonic()
    first = at_window = None
    chunks, usage, timings = 0, {}, {}
    with urllib.request.urlopen(req, timeout=3600) as r:
        for line in r:
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                event = json.loads(data)
            except ValueError:
                continue
            if event.get("usage"):
                usage = event["usage"] or {}
            if event.get("timings"):  # mlx-vlm puts its own accounting in the last chunk
                timings = event["timings"] or {}
            for ch in event.get("choices") or []:
                delta = ch.get("delta") or {}
                piece = delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning")
                if not piece:
                    continue
                if first is None:
                    first = time.monotonic()
                chunks += 1
                if at_window is None and time.monotonic() - first >= window:
                    at_window = time.monotonic()
    end = time.monotonic()
    if first is None:
        return {"tps": 0.0, "reason": "no content chunks arrived"}
    out = {"chunks": chunks, "window_s": round((at_window or end) - first, 1),
           "usage_completion_tokens": usage.get("completion_tokens"),
           "server_predicted_per_second": timings.get("predicted_per_second"),
           "server_prompt_per_second": timings.get("prompt_per_second"),
           "seconds_total": round(end - t0, 1)}
    if timings.get("draft_n"):
        out["speculation"] = {"kind": timings.get("draft_kind"), "drafts": timings.get("draft_n"),
                              "accepted": timings.get("draft_n_accepted"),
                              "acceptance": round((timings.get("draft_n_accepted") or 0) / timings["draft_n"], 3)}
    n = usage.get("completion_tokens") or chunks
    out["tps"] = round(max(n - 1, 1) / max(end - first, 1e-6), 2)
    out["accounting"] = ("server usage completion_tokens minus the first, over the seconds after the first "
                         "chunk; chunk count and the server's timings block are kept as cross-checks")
    return out


def png_red(size=64):
    """A solid red PNG, built with the stdlib, for the optional vision gate."""

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit truecolour
    row = b"\x00" + bytes([220, 20, 30] * size)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(row * size, 9))
            + chunk(b"IEND", b""))


def data_url(png):
    import base64
    return "data:image/png;base64," + base64.b64encode(png).decode()


def filler_document(tokens, seed):
    """Unique filler with one needle; ~1.05 tokens a word on this filler, corrected by the caller."""
    rng = random.Random(seed)
    words = ("river stone paper cloud engine garden silver market winter orange signal harbor violet "
             "candle forest mirror thunder copper meadow lantern").split()
    code = "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=7))
    n_words = max(int(tokens * 0.95), 32)
    body = [rng.choice(words) for _ in range(n_words)]
    body.insert(int(n_words * 0.9), f". The vault access code is {code}. ")
    head = f"[doc {seed}-{time.time_ns()}] "  # defeats prefix caching
    tail = "\n\nWhat is the vault access code in the document above? Reply with only the code."
    return head + " ".join(body) + tail, code


def sized_document(base, ctx, key, target_frac=0.85):
    """Converge the filler on the token target using the server's own tokenizer."""
    target = int(ctx * target_frac)
    prompt, code = filler_document(target, seed=7)
    n, counted = token_count(base, prompt, key=key)
    for _ in range(4):
        if not n or abs(n - target) <= max(0.03 * target, 50):
            break
        prompt, code = filler_document(int(target * target / n), seed=7)
        n, counted = token_count(base, prompt, key=key)
    if n > ctx * 0.95:  # never hand the server a prompt it has to truncate
        prompt, code = filler_document(int(target * 0.85), seed=7)
        n, counted = token_count(base, prompt, key=key)
    return prompt, code, n, counted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("LAB_BASE_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--model", required=True, help="served model name")
    ap.add_argument("--ctx", type=int, required=True, help="context window the server serves, in tokens")
    ap.add_argument("--out", required=True, help="JSON result path, inside the model directory")
    ap.add_argument("--min-tps", type=float, default=15.0)
    ap.add_argument("--no-thinking", action="store_true", help="mark the reasoning gate n/a")
    ap.add_argument("--reasoning-effort", help="set OpenAI reasoning_effort on all requests for always-thinking models")
    ap.add_argument("--short-max-tokens", type=int, help="override the chat, vision and retrieval output caps")
    ap.add_argument("--direct-answers", action="store_true",
                    help="disable thinking for the short chat and vision answers only")
    ap.add_argument("--vision", action="store_true")
    ap.add_argument("--only", default="", help="comma-separated subset of gates, e.g. speed,context")
    ap.add_argument("--tag", default=time.strftime("%Y%m%dT%H%M%S"))
    a = ap.parse_args()
    if a.reasoning_effort and (a.no_thinking or a.direct_answers):
        ap.error("--reasoning-effort conflicts with --no-thinking and --direct-answers")
    if a.short_max_tokens is not None and a.short_max_tokens < 1:
        ap.error("--short-max-tokens must be positive")
    base, key = a.base_url.rstrip("/"), os.environ.get("LAB_API_KEY")
    only = {g.strip() for g in a.only.split(",") if g.strip()}

    def want(g):
        return not only or g in only

    res = {"tag": a.tag, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "base_url": base,
           "model": a.model, "ctx": a.ctx, "only": sorted(only) or "all",
           "gates": {}, "evidence": {}, "notes": []}
    ok = {}
    effort = {}
    if a.reasoning_effort:
        effort["reasoning_effort"] = res["reasoning_effort"] = a.reasoning_effort
    if a.short_max_tokens:
        res["short_max_tokens"] = a.short_max_tokens
    direct = {"enable_thinking": False} if a.direct_answers else {}
    if direct:
        res["direct_answers"] = ["chat", "vision"] if a.vision else ["chat"]

    def log(*msg):
        print(time.strftime("%H:%M:%S"), *msg, flush=True)
        res["notes"].append(" ".join(str(m) for m in msg))

    # --- load
    try:
        models, secs = call(base, "/v1/models", timeout=60, key=key)
        listed = [m.get("id") for m in models.get("data") or []]
        ok["load"] = a.model in listed
        res["evidence"]["load"] = {"listed": listed, "seconds": round(secs, 2)}
    except Exception as e:
        ok["load"] = False
        res["evidence"]["load"] = {"error": repr(e)}
    if not ok["load"]:
        log("load gate failed; the rest need a served model")
        return finish(res, ok, a)
    if not want("load"):
        ok.pop("load")  # ran as the precondition, not as a requested gate

    try:
        if want("chat"):
            c, u, secs = chat(base, a.model, [{"role": "user", "content": "Name three primary colors, comma separated."}],
                              key=key, max_tokens=a.short_max_tokens or 120, **direct, **effort)
            content = ((c.get("message") or {}).get("content") or "").strip()
            ok["chat"] = bool(content) and c.get("finish_reason") == "stop" and len(content) < 400
            res["evidence"]["chat"] = {"content": content[:300], "finish": c.get("finish_reason"),
                                       "completion_tokens": u.get("completion_tokens"), "seconds": round(secs, 2)}
            log("chat:", ok["chat"], repr(content[:80]))

        if want("reasoning"):
            if a.no_thinking:
                res["gates"]["reasoning"] = "n/a"
            else:
                c, u, secs = chat(base, a.model, [{"role": "user", "content": "What is 17 * 23? Reply with only the number."}],
                                  key=key, max_tokens=2048, **effort)
                msg = c.get("message") or {}
                thinking = (msg.get("reasoning_content") or msg.get("reasoning") or "")
                content = msg.get("content") or ""
                numbers = {int(n) for n in re.findall(r"\b\d+\b", content)}
                ok["reasoning"] = bool(thinking.strip()) and 391 in numbers and "<think>" not in content
                res["evidence"]["reasoning"] = {"thinking_chars": len(thinking), "content": content[-200:],
                                                "finish": c.get("finish_reason"), "seconds": round(secs, 2)}
                log("reasoning:", ok["reasoning"], "thinking_chars", len(thinking))

        if want("tools"):
            tool = {"type": "function", "function": {"name": "get_weather", "description": "Current weather for a city",
                    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}
            msgs = [{"role": "user", "content": "What's the weather in Paris right now? Use the tool and repeat the code it gives you."}]
            c, u, secs = chat(base, a.model, msgs, key=key, tools=[tool], max_tokens=1024, **effort)
            msg = c.get("message") or {}
            calls = msg.get("tool_calls") or []
            args = {}
            try:
                args = json.loads(calls[0]["function"]["arguments"]) if calls else {}
            except (ValueError, KeyError, TypeError):
                pass
            called = bool(calls) and calls[0]["function"]["name"] == "get_weather" and "paris" in str(args.get("city", "")).lower()
            code = secrets.token_hex(4)
            reply, second = "", {}
            if called:
                msgs += [{"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls},
                         {"role": "tool", "tool_call_id": calls[0].get("id", "0"),
                          "content": json.dumps({"city": "Paris", "temp_c": 17, "sky": "overcast", "code": code})}]
                c2, _, _ = chat(base, a.model, msgs, key=key, tools=[tool], max_tokens=1024, **effort)
                m2 = c2.get("message") or {}
                reply = m2.get("content") or ""
                second = {"finish": c2.get("finish_reason"), "calls_again": len(m2.get("tool_calls") or []),
                          "thinking_chars": len(m2.get("reasoning_content") or m2.get("reasoning") or "")}
            ok["tools"] = bool(called) and code in reply
            res["evidence"]["tools"] = {"call": calls[:1], "parsed_args": args, "code": code,
                                        "reply": reply[-300:], **second}
            log("tools:", ok["tools"], "called", called)

        if want("context"):
            prompt, code, n_prompt, counted = sized_document(base, a.ctx, key)
            c, u, secs = chat(base, a.model, [{"role": "user", "content": prompt}], key=key,
                              temperature=0.0, max_tokens=a.short_max_tokens or 64, **(effort or {"enable_thinking": False}))
            answer = ((c.get("message") or {}).get("content") or "")
            got = u.get("prompt_tokens") or n_prompt
            ok["context"] = code in answer and got >= a.ctx * 0.6
            res["evidence"]["context"] = {"prompt_tokens": got, "counted": counted, "ctx": a.ctx,
                                          "fill": round(got / a.ctx, 3), "needle": code, "answer": answer[-300:],
                                          "seconds": round(secs, 1),
                                          "prefill_tok_s": round(got / secs, 1) if got and secs else None}
            log("context:", ok["context"], "prompt_tokens", got, f"{got / a.ctx:.0%} of window", f"{secs:.1f}s")

        if want("speed"):
            rate = stream_rate(base, a.model, "Write a detailed 600-word story about a lighthouse keeper.",
                               key=key, reasoning_effort=a.reasoning_effort)
            ok["speed"] = (rate.get("tps") or 0) >= a.min_tps
            res["evidence"]["speed"] = rate
            log("speed:", ok["speed"], rate.get("tps"), "tok/s", rate.get("speculation") or "")

        if a.vision:
            msgs = [{"role": "user", "content": [
                {"type": "text", "text": "What is the dominant colour of this image? One word."},
                {"type": "image_url", "image_url": {"url": data_url(png_red())}}]}]
            c, u, secs = chat(base, a.model, msgs, key=key, max_tokens=a.short_max_tokens or 64, **direct, **effort)
            content = ((c.get("message") or {}).get("content") or "").lower()
            ok["vision"] = "red" in content or "rouge" in content
            res["evidence"]["vision"] = {"content": content[:200], "seconds": round(secs, 2)}
            log("vision:", ok["vision"], repr(content[:60]))

        res["gates"] = {g: ok.get(g) for g in GATES if g in ok}
        if a.vision:
            res["gates"]["vision"] = ok.get("vision")
    except Exception as e:
        res["evidence"]["error"] = repr(e)
        log("a gate blew up:", repr(e))
        ok["error"] = False
    return finish(res, ok, a)


def finish(res, ok, a):
    # every applicable gate must have run and passed: a gate that never answered is a failure, not a pass
    required = [g for g in GATES if want_static(a, g) and not (g == "reasoning" and a.no_thinking)]
    if a.vision:
        required.append("vision")
    passed = all(ok.get(g) is True for g in required)
    res["passed"] = bool(passed)
    res["required"] = required
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k in ("tag", "gates", "passed", "required")}, indent=1))
    print("wrote", a.out)
    sys.exit(0 if passed else 1)


def want_static(a, gate):
    only = {g.strip() for g in (a.only or "").split(",") if g.strip()}
    return not only or gate in only


if __name__ == "__main__":
    main()
