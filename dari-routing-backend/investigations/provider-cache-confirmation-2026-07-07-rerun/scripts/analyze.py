#!/usr/bin/env python3
"""
Position-aware analysis of provider-direct cache probe JSONL.

Classifies each model's cache identity across reasoning variants:
  shared            - non-off variants read the prefix warmed by other variants
  effort_sensitive  - changing effort forces a fresh write / no read
  offish_shared     - off-ish variants share, non-off separated (mixed)
  best_effort       - hits are noisy/inconsistent even same-mode (OpenAI)
  unavailable       - model/endpoint failed
Reads all provcache-*.jsonl passed as args (or all in ../results).

A "hit" = a cache READ of a meaningful chunk of the warmed prefix.
For Anthropic we also look at cache_creation (write) to distinguish a
re-write (effort-sensitive) from a read (shared).
"""
import glob
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(os.path.dirname(HERE), "results")

OFFISH = {"omitted", "off", "none"}


def load(paths):
    rows = []
    for p in paths:
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                if r.get("type") == "call":
                    rows.append(r)
    return rows


def is_hit(r, prefix_floor):
    c = r.get("cached_tokens") or 0
    return c >= prefix_floor


def summarize_model(mid, rows):
    provider = rows[0]["provider"]
    # per-model prefix size estimate from max input_tokens seen on success
    ins = [r["input_tokens"] for r in rows if r.get("input_tokens")]
    prefix = max(ins) if ins else 0
    floor = max(1024, int(prefix * 0.5))  # meaningful read threshold

    # supported / rejected variants
    supported, rejected = set(), {}
    for r in rows:
        v = r["variant"]
        if 200 <= r["status"] < 300:
            supported.add(v)
        elif r["status"] == 400:
            rejected[v] = (r.get("error") or "")[:120]

    seqs = defaultdict(list)
    for r in rows:
        seqs[r["sequence_name"]].append(r)
    for k in seqs:
        seqs[k].sort(key=lambda r: r["sequence_step"])

    # Decisive metric: among alt-* sequences, once the prefix is warmed
    # (step >= 2), what fraction of steps hit, split by whether the step's
    # variant equals the sequence's warming/off anchor vs a different effort.
    same_hits = same_tot = 0      # same-mode repeats (baselines)
    cross_hits = cross_tot = 0    # a variant reading a prefix warmed by a DIFFERENT variant
    writes_on_cross = 0           # anthropic: cross steps that re-wrote (creation>0)
    reads_on_cross = 0
    traces = {}

    for name, steps in seqs.items():
        ok = [s for s in steps if 200 <= s["status"] < 300]
        if not ok:
            continue
        trace = []
        prev_variants = []
        for i, s in enumerate(ok):
            v = s["variant"]
            c = s.get("cached_tokens") or 0
            w = s.get("cache_creation_input_tokens") or 0
            hit = c >= floor
            trace.append(f"{v}:rd{c}" + (f"/wr{w}" if w else "") + ("*" if hit else ""))
            if i > 0:
                warmed_by = set(prev_variants)
                if name.startswith("same-"):
                    same_tot += 1
                    same_hits += 1 if hit else 0
                else:
                    # cross-mode iff a different variant already appeared before
                    if v not in warmed_by and (warmed_by - {v}):
                        cross_tot += 1
                        cross_hits += 1 if hit else 0
                        if provider == "anthropic":
                            if w and not hit:
                                writes_on_cross += 1
                            elif hit:
                                reads_on_cross += 1
                    else:
                        same_tot += 1
                        same_hits += 1 if hit else 0
            prev_variants.append(v)
        traces[name] = " ".join(trace)

    same_rate = (same_hits / same_tot) if same_tot else None
    cross_rate = (cross_hits / cross_tot) if cross_tot else None

    # classification
    verdict = classify(provider, mid, supported, same_rate, cross_rate,
                       writes_on_cross, reads_on_cross, prefix)

    return {
        "model_id": mid, "provider": provider, "prefix_tokens": prefix,
        "hit_floor": floor, "supported": sorted(supported), "rejected": rejected,
        "same_mode_hit_rate": rd(same_rate), "same_mode_n": same_tot,
        "cross_mode_hit_rate": rd(cross_rate), "cross_mode_n": cross_tot,
        "anthropic_cross_reads": reads_on_cross, "anthropic_cross_rewrites": writes_on_cross,
        "verdict": verdict, "traces": traces,
    }


def classify(provider, mid, supported, same_rate, cross_rate, writes_x, reads_x, prefix):
    if same_rate is None and cross_rate is None:
        return "unavailable" if prefix == 0 else "no-variant (same-mode only)"
    if provider == "anthropic":
        if reads_x + writes_x == 0:
            return "shared? (no cross samples)"
        if writes_x > 0 and reads_x == 0:
            return "effort_sensitive (cross-effort re-writes cache)"
        if reads_x > 0 and writes_x == 0:
            return "shared (cross-effort reads warmed system cache)"
        return f"mixed (reads={reads_x} rewrites={writes_x})"
    # openai / fireworks: best-effort; compare cross vs same rate
    if cross_rate is None:
        return "no cross samples"
    if same_rate is not None and same_rate < 0.5:
        return "best_effort/uncertain (same-mode itself noisy)"
    if cross_rate >= 0.6 * (same_rate or 1):
        return "shared (cross-effort reads warmed prefix ~= same-mode)"
    if cross_rate <= 0.2:
        return "effort_sensitive? (cross-effort rarely hits)"
    return "best_effort/mixed"


def rd(x):
    return None if x is None else round(x, 3)


def main():
    paths = sys.argv[1:] or sorted(glob.glob(os.path.join(RESULTS, "provcache-*.jsonl")))
    rows = load(paths)
    by_model = defaultdict(list)
    for r in rows:
        by_model[r["model_id"]].append(r)

    summaries = []
    for mid, mrows in by_model.items():
        summaries.append(summarize_model(mid, mrows))
    summaries.sort(key=lambda s: (s["provider"], s["model_id"]))

    for s in summaries:
        print(f"\n### {s['model_id']}  [{s['provider']}]  prefix~{s['prefix_tokens']}tok floor={s['hit_floor']}")
        print(f"    supported: {s['supported']}")
        if s["rejected"]:
            print(f"    rejected:  {list(s['rejected'].keys())}")
        print(f"    same-mode hit rate: {s['same_mode_hit_rate']} (n={s['same_mode_n']})  "
              f"cross-mode hit rate: {s['cross_mode_hit_rate']} (n={s['cross_mode_n']})")
        if s["provider"] == "anthropic":
            print(f"    anthropic cross-effort: reads={s['anthropic_cross_reads']} rewrites={s['anthropic_cross_rewrites']}")
        print(f"    VERDICT: {s['verdict']}")
        for name, tr in s["traces"].items():
            print(f"       {name}: {tr}")

    out = os.path.join(RESULTS, "analysis-summary.json")
    with open(out, "w") as f:
        json.dump({"sources": paths, "models": summaries}, f, indent=2)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
