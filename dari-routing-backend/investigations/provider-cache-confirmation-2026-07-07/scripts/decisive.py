#!/usr/bin/env python3
"""
Decisive isolation test: separate "shared cache across reasoning variants" from
"each variant reads only its own prior write".

Design: for a fresh isolation key, warm ONE anchor variant N times (so its cache
is written AND propagated), then send a CROSS variant that has NEVER been used
for this key. If the cross variant reads the anchor-warmed prefix => SHARED.
If it misses / re-writes while a following anchor still reads => EFFORT-SENSITIVE.

This removes the interleave confound in the main matrix (where a cross variant
could read its own earlier write).

Triples come from CLI as: model_id,anchor,cross  (repeatable)
Warm count via PROBE_WARM (default 4).
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe  # noqa: E402

WARM = int(os.environ.get("PROBE_WARM", "4"))
WAIT = float(os.environ.get("PROBE_WAIT_MS", "6000")) / 1000.0
probe.RUN_ID = f"decisive-{probe.datetime.now(probe.timezone.utc).strftime('%Y-%m-%dT%H-%M-%S')}"
probe.RAW_PATH = os.path.join(probe.RESULTS, f"{probe.RUN_ID}.jsonl")


def run(model, anchor, cross):
    ik = probe.short_key(f"{probe.RUN_ID}:{model['id']}:{anchor}->{cross}")
    prompt = probe.seq_prefix(ik)
    # warm anchor, then first-ever cross, then anchor, then cross again
    plan = [anchor] * WARM + [cross, anchor, cross]
    print(f"\n== {model['id']}  anchor={anchor} cross={cross} (warm x{WARM}) ==", flush=True)
    for i, v in enumerate(plan):
        st, js, desc = probe.call_provider(model, ik, prompt, v)
        u = probe.extract_usage(model["provider"], js)
        c = u.get("cached_tokens") or 0
        w = u.get("cache_creation_input_tokens") or 0
        kind = "anchor" if v == anchor else "CROSS"
        first_cross = (kind == "CROSS" and i == WARM)
        row = {
            "type": "call", "run_id": probe.RUN_ID, "timestamp": probe.now_iso(),
            "provider": model["provider"], "model_id": model["id"], "native_model": model["native"],
            "endpoint": probe.ENDPOINT[model["provider"]],
            "sequence_name": f"decisive-{anchor}->{cross}", "sequence_step": i + 1,
            "sequence_length": len(plan), "variant": v, "role": kind,
            "first_ever_cross": first_cross,
            "cache_key_or_session_id": ik, "cache_key_transport": probe.TRANSPORT[model["provider"]],
            "prompt_isolation_key": ik, "reasoning_payload_sent": desc, "status": st,
            "error": (None if 200 <= st < 300 else str(js)[:300]),
            "input_tokens": u.get("input_tokens"), "cached_tokens": c,
            "cache_creation_input_tokens": w, "output_tokens": u.get("output_tokens"),
            "reasoning_tokens": u.get("reasoning_tokens"), "raw_usage": u.get("raw_usage"),
            "source_agent": "main",
        }
        probe.write_row(row)
        flag = "  <-- FIRST-EVER CROSS" if first_cross else ""
        print(f"  step{i+1:>2} {kind:<6} {v:<8} status={st} rd={c} wr={w}{flag}", flush=True)
        time.sleep(WAIT)


def main():
    triples = []
    for arg in sys.argv[1:]:
        mid, anchor, cross = arg.split(",")
        model = next(m for m in probe.CATALOG if m["id"] == mid)
        triples.append((model, anchor, cross))
    probe.write_row({"type": "run_start", "run_id": probe.RUN_ID,
                     "test": "decisive-isolation", "warm": WARM,
                     "triples": [f"{m['id']}:{a}->{c}" for m, a, c in triples]})
    print(f"[{probe.RUN_ID}] -> {probe.RAW_PATH}", flush=True)
    for model, anchor, cross in triples:
        run(model, anchor, cross)
    probe.write_row({"type": "run_complete", "run_id": probe.RUN_ID})
    print(f"[{probe.RUN_ID}] done", flush=True)


if __name__ == "__main__":
    main()
