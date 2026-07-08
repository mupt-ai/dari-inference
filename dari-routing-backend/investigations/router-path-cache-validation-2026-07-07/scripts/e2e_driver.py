#!/usr/bin/env python3
"""
Router/Pi-path cache validation driver.

Sends chat-completions requests through the LOCAL Dari routing runtime
(heuristic single-model routers) and records:
  - HTTP status, X-Dari-Selected-Model, X-Dari-Conversation-Id
  - response-body usage (when present)
Then fetches the stored routing rows (provider.usage cache counters) per router
and aligns them with the call order.

Sequences mirror the decisive provider-direct design: warm one anchor reasoning
variant, then send a first-ever cross variant on the byte-identical prompt.
Conversation/prefix reuse (and therefore Pi sessionId -> provider cache key)
comes from the router's own prefix-chain machinery, NOT from anything we set.

Env: DARI_API_URL, ROUTING_URL, ROUTING_API_KEY, DARI_API_KEY, plus router ids
ROUTER_RPATH_{NANO,41MINI,SONNET,HAIKU,GLM}.
"""
import json
import os
import ssl
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(os.path.dirname(HERE), "results")
os.makedirs(RESULTS, exist_ok=True)
RUN_ID = "rpath-" + datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
RAW = os.path.join(RESULTS, RUN_ID + ".jsonl")

API = os.environ["DARI_API_URL"]
ROUTING = os.environ["ROUTING_URL"]
RKEY = os.environ["ROUTING_API_KEY"]
AKEY = os.environ.get("DARI_API_KEY", "dari_test")
WAIT = 6.0

SALT_BASE = RUN_ID  # per-run isolation; per-sequence salt appended
PREFIX_LINES = [
    f"Router-path cache validation stable line {i:03d}: byte-identical prompt text used to "
    f"warm and re-read the provider prompt cache through the Dari routing runtime and pi-ai, "
    f"for reasoning-scope classification and estimator calibration."
    for i in range(1, 151)
]


def prompt_for(seq_key):
    return f"Sequence isolation salt: {SALT_BASE}:{seq_key}\n" + "\n".join(PREFIX_LINES) + \
        "\nReply with exactly the single word: OK."


def write_row(row):
    with open(RAW, "a") as f:
        f.write(json.dumps(row) + "\n")


def post(url, headers, body, timeout=180):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("content-type", "application/json")
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, dict(e.headers), json.loads(raw)
        except Exception:
            return e.code, dict(e.headers), {"raw": raw[:800]}
    except Exception as e:
        return 0, {}, {"error": {"message": f"{type(e).__name__}: {e}"}}


def get(url, headers, timeout=60):
    req = urllib.request.Request(url, method="GET")
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def call(router_id, model_label, seq_name, step, seq_len, variant, seq_key):
    body = {
        "model": "dari/routing",
        "messages": [{"role": "user", "content": prompt_for(seq_key)}],
    }
    if not model_label.startswith("anthropic/"):
        body["max_tokens"] = 512
    if variant not in ("omitted",):
        body["reasoning_effort"] = variant
    started = time.time()
    st, hdrs, js = post(f"{ROUTING}/{router_id}/chat/completions",
                        {"authorization": f"Bearer {RKEY}"}, body)
    usage = js.get("usage") or {}
    err = None
    if st < 200 or st >= 300:
        err = json.dumps(js.get("error") or js)[:500]
    row = {
        "type": "call", "run_id": RUN_ID, "timestamp": datetime.now(timezone.utc).isoformat(),
        "transport": "router_pi_path", "router_id": router_id, "model_id": model_label,
        "sequence_name": seq_name, "sequence_step": step, "sequence_length": seq_len,
        "variant": variant, "prompt_isolation_key": f"{SALT_BASE}:{seq_key}",
        "status": st, "error": err,
        "selected_model": hdrs.get("X-Dari-Selected-Model"),
        "conversation_id": hdrs.get("X-Dari-Conversation-Id"),
        "body_usage": usage, "elapsed_ms": int((time.time() - started) * 1000),
        "source_agent": "main-fable",
    }
    write_row(row)
    return row


def run_sequence(label, router_id, model_label, variants, seq_key):
    print(f"\n== {label}: {' -> '.join(variants)} ==", flush=True)
    conv = None
    for i, v in enumerate(variants):
        r = call(router_id, model_label, label, i + 1, len(variants), v, seq_key)
        conv_now = r["conversation_id"]
        stable = "SAME-CONV" if conv is None or conv_now == conv else "CONV-CHANGED!"
        conv = conv or conv_now
        u = r["body_usage"]
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
        print(f"  step{i+1} {v:<8} status={r['status']} conv={str(conv_now)[:8]} {stable} "
              f"prompt={u.get('prompt_tokens')} cached(body)={cached} "
              f"{('ERR: ' + str(r['error'])[:160]) if r['error'] else ''}", flush=True)
        time.sleep(WAIT)


def fetch_rows(router_id, label):
    js = get(f"{API}/v1/organizations/current/routers/{router_id}/requests",
             {"authorization": f"Bearer {AKEY}"})
    rows = js.get("requests") or js.get("items") or js
    out = []
    for r in reversed(rows):  # oldest first
        prov = (r.get("provider") or {}).get("usage") or {}
        out.append({
            "type": "stored_row", "run_id": RUN_ID, "router_label": label,
            "router_id": router_id, "status": r.get("status"),
            "selected_model": r.get("selected_model"),
            "error_code": r.get("error_code"), "error_message": r.get("error_message"),
            "received_at": r.get("received_at"),
            "prefix_match_depth": r.get("prefix_match_depth"),
            "prefix_warm_tokens": r.get("prefix_warm_tokens"),
            "provider_input_tokens": prov.get("input_tokens"),
            "provider_cache_read_tokens": prov.get("cache_read_tokens"),
            "provider_cache_write_tokens": prov.get("cache_write_tokens"),
            "provider_output_tokens": prov.get("output_tokens"),
        })
        write_row(out[-1])
    return out


def main():
    R = {k: os.environ[f"ROUTER_RPATH_{k}"] for k in ["NANO", "41MINI", "SONNET", "HAIKU", "GLM"]}
    write_row({"type": "run_start", "run_id": RUN_ID, "routers": R,
               "prompt_chars": len(prompt_for("x"))})
    print(f"[{RUN_ID}] -> {RAW}", flush=True)

    # 1. metadata-gate E2E checks
    run_sequence("41mini-reject-low", R["41MINI"], "openai/gpt-4.1-mini", ["low"], "41mini-rej")
    run_sequence("nano-minimal-overexposure", R["NANO"], "openai/gpt-5.4-nano", ["minimal"], "nano-min")
    run_sequence("sonnet-minimal-probe", R["SONNET"], "anthropic/claude-sonnet-4-6", ["minimal"], "sonnet-min")

    # 2. cache identity through router/Pi
    run_sequence("nano-decisive", R["NANO"], "openai/gpt-5.4-nano",
                 ["omitted", "omitted", "omitted", "high", "omitted", "high"], "nano-dec")
    run_sequence("sonnet-decisive", R["SONNET"], "anthropic/claude-sonnet-4-6",
                 ["low", "low", "low", "high", "low", "high"], "sonnet-dec")
    run_sequence("haiku-decisive", R["HAIKU"], "anthropic/claude-haiku-4-5",
                 ["low", "low", "low", "high", "low", "high"], "haiku-dec")
    run_sequence("glm-decisive", R["GLM"], "fireworks/zai-org/GLM-5.2",
                 ["omitted", "omitted", "omitted", "high", "omitted", "high"], "glm-dec")
    run_sequence("41mini-cache-sanity", R["41MINI"], "openai/gpt-4.1-mini",
                 ["omitted", "omitted"], "41mini-cache")

    # 3. stored rows (provider usage cache counters)
    print("\n==== STORED ROUTING ROWS (oldest first) ====", flush=True)
    for label, rid in R.items():
        print(f"\n-- {label} ({rid}) --", flush=True)
        for r in fetch_rows(rid, label):
            print(f"  {r['received_at']} status={r['status']} sel={r['selected_model']} "
                  f"in={r['provider_input_tokens']} rd={r['provider_cache_read_tokens']} "
                  f"wr={r['provider_cache_write_tokens']} out={r['provider_output_tokens']} "
                  f"prefix_depth={r['prefix_match_depth']} warm={r['prefix_warm_tokens']} "
                  f"{('ERR ' + str(r['error_code'])) if r['error_code'] else ''}", flush=True)

    write_row({"type": "run_complete", "run_id": RUN_ID})
    print(f"\n[{RUN_ID}] done -> {RAW}", flush=True)


if __name__ == "__main__":
    main()
