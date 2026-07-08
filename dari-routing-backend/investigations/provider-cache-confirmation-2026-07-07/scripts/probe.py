#!/usr/bin/env python3
"""
Independent provider-direct cache-identity probe.

Question: for each exposed router model, does changing the reasoning/thinking
configuration between two otherwise byte-identical prompts (same cached prefix,
same cache key/session) create a SEPARATE provider cache identity, or is the
cache SHARED across reasoning variants?

Design goals that differ from the prior investigation:
  * Decisive, position-aware, replicated sequences (same-mode baselines +
    interleaved cross-mode) so best-effort cache noise can be separated from a
    real effort partition.
  * Per-sequence isolation key PREPENDED to the prefix so no two sequences can
    share a warmed prefix.
  * Match Dari/Pi provider payload shapes as closely as possible.

Env: OPENAI_API_KEY, ANTHROPIC_API_KEY, FIREWORKS_API_KEY.
Config via env:
  PROBE_ONLY_PROVIDER = openai|anthropic|fireworks  (filter)
  PROBE_ONLY_MODELS   = comma list of model ids
  PROBE_REPEAT        = same-mode repeats (default 3)
  PROBE_ALT_PAIRS     = interleave pairs (default 4)
  PROBE_WAIT_MS       = wait between calls (default 6000)
  PROBE_MAX_OUT       = max output tokens (default 64)
  PROBE_RUN_TAG       = tag appended to run id
"""
import hashlib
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

KEYS = {
    "openai": os.environ.get("OPENAI_API_KEY"),
    "anthropic": os.environ.get("ANTHROPIC_API_KEY"),
    "fireworks": os.environ.get("FIREWORKS_API_KEY"),
}

REPEAT = int(os.environ.get("PROBE_REPEAT", "3"))
ALT_PAIRS = int(os.environ.get("PROBE_ALT_PAIRS", "4"))
WAIT_S = float(os.environ.get("PROBE_WAIT_MS", "6000")) / 1000.0
RETRY_WAIT_S = float(os.environ.get("PROBE_RETRY_WAIT_MS", "15000")) / 1000.0
MAX_OUT = int(os.environ.get("PROBE_MAX_OUT", "64"))
ONLY_PROVIDER = os.environ.get("PROBE_ONLY_PROVIDER", "").strip()
ONLY_MODELS = {m.strip() for m in os.environ.get("PROBE_ONLY_MODELS", "").split(",") if m.strip()}
RUN_TAG = os.environ.get("PROBE_RUN_TAG", "").strip()
SOURCE_AGENT = os.environ.get("PROBE_SOURCE_AGENT", "main")

_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
RUN_ID = f"provcache-{_ts}" + (f"-{RUN_TAG}" if RUN_TAG else "")
RAW_PATH = os.path.join(RESULTS, f"{RUN_ID}.jsonl")

# ~5k token stable prefix: 170 lines of fixed, self-similar text.
PREFIX = "\n".join(
    f"Provider cache identity confirmation, stable prefix line {i:03d}: byte-identical text "
    f"used to warm and re-read the provider prompt cache across reasoning variants for "
    f"fixed-turn cost calibration and cache-scope classification."
    for i in range(1, 171)
)
USER_TEXT = "Reply with exactly the single word: OK."

def _ssl_ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        for p in ("/etc/ssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem"):
            if os.path.exists(p):
                return ssl.create_default_context(cafile=p)
        return ssl.create_default_context()


SSL_CTX = _ssl_ctx()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def short_key(s):
    return "pc_" + hashlib.sha256(s.encode()).hexdigest()[:40]


def write_row(row):
    with open(RAW_PATH, "a") as f:
        f.write(json.dumps(row) + "\n")


def post_json(url, headers, body, timeout=120):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("content-type", "application/json")
    # Fireworks sits behind Cloudflare, which 1010-blocks the default
    # Python-urllib User-Agent; send a normal browser UA.
    req.add_header("user-agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                                 "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:1500]}
    except Exception as e:
        return 0, {"error": {"message": f"{type(e).__name__}: {e}"}}


# ---------------- provider payload builders (match Dari/Pi shapes) ----------------

def seq_prefix(isolation_key):
    # isolation key PREPENDED: distinct first tokens => no cross-sequence prefix sharing
    return f"Sequence isolation key: {isolation_key}\n{PREFIX}"


def openai_reasoning(variant):
    # omitted -> no reasoning field; explicit level -> reasoning.effort
    if variant in ("omitted", "off"):
        return None
    return {"effort": variant}


def call_openai(native, cache_key, prompt, variant):
    body = {
        "model": native,
        "prompt_cache_key": cache_key,
        "input": [
            {"role": "system", "content": [{"type": "input_text", "text": prompt}]},
            {"role": "user", "content": [{"type": "input_text", "text": USER_TEXT}]},
        ],
        "max_output_tokens": max(MAX_OUT, 256 if variant in ("high", "xhigh") else MAX_OUT),
        "store": False,
    }
    r = openai_reasoning(variant)
    if r:
        body["reasoning"] = r
    payload_desc = f"reasoning.effort={r['effort']}" if r else "reasoning omitted"
    st, js = post_json("https://api.openai.com/v1/responses",
                       {"authorization": f"Bearer {KEYS['openai']}"}, body)
    return st, js, payload_desc


def anthropic_budget(variant):
    return {"minimal": 1024, "low": 2048, "medium": 8192, "high": 16384, "xhigh": 24576}.get(variant, 2048)


def call_anthropic(native, cache_key, prompt, variant, thinking_mode):
    body = {
        "model": native,
        "max_tokens": MAX_OUT,
        "system": [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": USER_TEXT}],
    }
    if variant == "omitted":
        payload_desc = "thinking omitted"
    elif variant == "off":
        body["thinking"] = {"type": "disabled"}
        payload_desc = "thinking.type=disabled"
    elif thinking_mode == "adaptive":
        body["thinking"] = {"type": "adaptive", "display": "summarized"}
        body["output_config"] = {"effort": variant}
        body["max_tokens"] = max(MAX_OUT, 512)
        payload_desc = f"thinking.type=adaptive+output_config.effort={variant}"
    else:  # budget
        budget = anthropic_budget(variant)
        body["thinking"] = {"type": "enabled", "budget_tokens": budget, "display": "summarized"}
        body["max_tokens"] = budget + MAX_OUT
        payload_desc = f"thinking.type=enabled budget={budget}"
    st, js = post_json("https://api.anthropic.com/v1/messages",
                       {"x-api-key": KEYS["anthropic"], "anthropic-version": "2023-06-01"}, body)
    return st, js, payload_desc


def call_fireworks(native, cache_key, prompt, variant):
    body = {
        "model": native,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": USER_TEXT},
        ],
        "max_tokens": MAX_OUT,
    }
    if variant not in ("omitted", "off"):
        body["reasoning_effort"] = variant
    payload_desc = ("reasoning_effort omitted" if variant in ("omitted", "off")
                    else f"reasoning_effort={variant}")
    st, js = post_json("https://api.fireworks.ai/inference/v1/chat/completions",
                       {"authorization": f"Bearer {KEYS['fireworks']}",
                        "session_id": cache_key,
                        "x-session-affinity": cache_key,
                        "x-client-request-id": cache_key}, body)
    return st, js, payload_desc


# ---------------- usage extraction ----------------

def extract_usage(provider, js):
    u = (js or {}).get("usage") or {}
    out = {"raw_usage": u}
    if provider == "openai":
        out.update(
            input_tokens=u.get("input_tokens"),
            cached_tokens=(u.get("input_tokens_details") or {}).get("cached_tokens"),
            cache_creation_input_tokens=None,
            output_tokens=u.get("output_tokens"),
            reasoning_tokens=(u.get("output_tokens_details") or {}).get("reasoning_tokens"),
            total_tokens=u.get("total_tokens"),
        )
    elif provider == "anthropic":
        out.update(
            input_tokens=u.get("input_tokens"),
            cached_tokens=u.get("cache_read_input_tokens"),
            cache_creation_input_tokens=u.get("cache_creation_input_tokens"),
            output_tokens=u.get("output_tokens"),
            reasoning_tokens=(u.get("output_tokens_details") or {}).get("thinking_tokens"),
            total_tokens=None,
        )
    else:
        out.update(
            input_tokens=u.get("prompt_tokens"),
            cached_tokens=(u.get("prompt_tokens_details") or {}).get("cached_tokens"),
            cache_creation_input_tokens=None,
            output_tokens=u.get("completion_tokens"),
            reasoning_tokens=None,
            total_tokens=u.get("total_tokens"),
        )
    return out


def is_unsupported_reasoning(status, js):
    msg = json.dumps((js or {}).get("error") or {}).lower()
    return status == 400 and any(s in msg for s in
                                 ["unsupported value", "not supported", "unsupported_reasoning",
                                  "invalid", "must be one of", "reasoning_effort"])


# ---------------- catalog ----------------
# off_anchors: off-ish variants (share-expected). nonoffs: explicit efforts to test.
# probe_extra: candidate variants to check support once (record accept/reject).
def M(id, provider, native, off_anchors, nonoffs, probe_extra=(), thinking_mode=None, note=None):
    return dict(id=id, provider=provider, native=native, off_anchors=off_anchors,
                nonoffs=nonoffs, probe_extra=list(probe_extra), thinking_mode=thinking_mode, note=note)


CATALOG = [
    M("openai/gpt-5.5-pro", "openai", "gpt-5.5-pro", ["omitted"], ["high"], ["medium", "xhigh"]),
    M("openai/gpt-5.5", "openai", "gpt-5.5", ["omitted"], ["low", "high"], ["medium", "none", "minimal", "xhigh"]),
    M("openai/gpt-4.1-mini", "openai", "gpt-4.1-mini", ["omitted"], [], ["low"]),
    M("openai/o3", "openai", "o3", ["omitted"], ["low", "high"], ["medium", "none", "minimal"]),
    M("openai/o4-mini", "openai", "o4-mini", ["omitted"], ["low", "high"], ["medium", "none", "minimal"]),
    M("openai/gpt-5.4-mini", "openai", "gpt-5.4-mini", ["omitted"], ["low", "high"], ["medium", "none", "minimal", "xhigh"]),
    M("openai/gpt-5.4-nano", "openai", "gpt-5.4-nano", ["omitted"], ["low", "high"], ["medium", "none", "minimal", "xhigh"]),
    M("anthropic/claude-opus-4-8", "anthropic", "claude-opus-4-8", ["omitted", "off"], ["low", "high"], ["medium", "xhigh"], thinking_mode="adaptive"),
    M("anthropic/claude-sonnet-4-6", "anthropic", "claude-sonnet-4-6", ["omitted", "off"], ["low", "high"], ["medium"], thinking_mode="adaptive"),
    M("anthropic/claude-haiku-4-5", "anthropic", "claude-haiku-4-5", ["omitted", "off"], ["low", "high"], ["medium"], thinking_mode="budget"),
    M("fireworks/deepseek-ai/DeepSeek-V4-Pro", "fireworks", "accounts/fireworks/models/deepseek-v4-pro", ["omitted"], ["low", "high"], ["none", "medium", "minimal"]),
    M("fireworks/deepseek-ai/DeepSeek-V4-Flash", "fireworks", "accounts/fireworks/models/deepseek-v4-flash", ["omitted"], ["low", "high"], ["none", "medium", "minimal"]),
    M("fireworks/zai-org/GLM-5.2", "fireworks", "accounts/fireworks/models/glm-5p2", ["omitted"], ["low", "high"], ["none", "medium", "minimal", "max"]),
    M("fireworks/nvidia/Nemotron-120B-A12B", "fireworks", "accounts/fireworks/models/nemotron-120b-a12b", ["omitted"], [], [], note="expected-unavailable"),
]

TRANSPORT = {"openai": "openai.prompt_cache_key", "anthropic": "anthropic.cache_control",
             "fireworks": "fireworks.session_affinity_headers"}
ENDPOINT = {"openai": "/v1/responses", "anthropic": "/v1/messages", "fireworks": "/v1/chat/completions"}


def build_sequences(model):
    o = model["off_anchors"]
    n = model["nonoffs"]
    seqs = []
    for v in o + n:
        seqs.append((f"same-{v}", [v] * REPEAT))
    if len(o) >= 2:
        seqs.append((f"altoff-{o[0]}-{o[1]}", [o[0], o[1]] * ALT_PAIRS))
    for v in n:
        seqs.append((f"alt-{o[0]}-{v}", [o[0], v] * ALT_PAIRS))
    if len(n) >= 2:
        seqs.append((f"alt-{n[0]}-{n[-1]}", [n[0], n[-1]] * ALT_PAIRS))
        seqs.append((f"triad-{o[0]}-{n[0]}-{n[-1]}", [o[0], n[0], n[-1]] * 2))
    return seqs


def call_provider(model, cache_key, prompt, variant):
    p = model["provider"]
    if p == "openai":
        return call_openai(model["native"], cache_key, prompt, variant)
    if p == "anthropic":
        return call_anthropic(model["native"], cache_key, prompt, variant, model["thinking_mode"])
    return call_fireworks(model["native"], cache_key, prompt, variant)


def do_call(model, seq_name, seq_len, step, variant, cache_key, iso_key, prompt):
    started = time.time()
    st, js, payload_desc = call_provider(model, cache_key, prompt, variant)
    # one retry on transient errors
    if st in (429, 500, 502, 503, 529):
        time.sleep(RETRY_WAIT_S)
        st, js, payload_desc = call_provider(model, cache_key, prompt, variant)
    usage = extract_usage(model["provider"], js)
    err = None
    if st < 200 or st >= 300:
        err = json.dumps((js or {}).get("error") or js)[:600]
    row = {
        "type": "call", "run_id": RUN_ID, "timestamp": now_iso(),
        "provider": model["provider"], "model_id": model["id"], "native_model": model["native"],
        "endpoint": ENDPOINT[model["provider"]], "sequence_name": seq_name,
        "sequence_step": step, "sequence_length": seq_len, "variant": variant,
        "cache_key_or_session_id": cache_key, "cache_key_transport": TRANSPORT[model["provider"]],
        "prompt_isolation_key": iso_key, "reasoning_payload_sent": payload_desc,
        "status": st, "error": err,
        "input_tokens": usage.get("input_tokens"),
        "cached_tokens": usage.get("cached_tokens"),
        "cache_creation_input_tokens": usage.get("cache_creation_input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "reasoning_tokens": usage.get("reasoning_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "raw_usage": usage.get("raw_usage"),
        "elapsed_ms": int((time.time() - started) * 1000),
        "source_agent": SOURCE_AGENT,
    }
    write_row(row)
    return row


def main():
    models = [m for m in CATALOG
              if (not ONLY_PROVIDER or m["provider"] == ONLY_PROVIDER)
              and (not ONLY_MODELS or m["id"] in ONLY_MODELS)]
    write_row({"type": "run_start", "run_id": RUN_ID, "raw_path": RAW_PATH,
               "repeat": REPEAT, "alt_pairs": ALT_PAIRS, "wait_s": WAIT_S,
               "max_out": MAX_OUT, "prefix_chars": len(PREFIX),
               "models": [m["id"] for m in models], "source_agent": SOURCE_AGENT})
    print(f"[{RUN_ID}] {len(models)} models -> {RAW_PATH}", flush=True)

    for model in models:
        if not KEYS.get(model["provider"]):
            write_row({"type": "model_skipped", "model_id": model["id"], "reason": "missing key"})
            continue
        unsupported = set()
        print(f"  == {model['id']} ==", flush=True)

        # Phase 1: support probe for extra candidate variants (isolated key each)
        for v in model["probe_extra"]:
            ik = short_key(f"{RUN_ID}:{model['id']}:probe:{v}")
            row = do_call(model, f"probe-{v}", 1, 1, v, ik, ik, seq_prefix(ik))
            status = "OK" if 200 <= row["status"] < 300 else f"REJECT({row['status']})"
            print(f"     probe {v}: {status}", flush=True)
            if is_unsupported_reasoning(row["status"], {"error": {"message": row.get('error') or ''}}) or (row["status"] and not (200 <= row["status"] < 300)):
                unsupported.add(v)
            time.sleep(WAIT_S)

        if model.get("note") == "expected-unavailable":
            continue

        # Phase 2: decisive sequences
        for seq_name, variants in build_sequences(model):
            ik = short_key(f"{RUN_ID}:{model['id']}:{seq_name}")
            cache_key = ik
            prompt = seq_prefix(ik)
            hits = []
            for i, v in enumerate(variants):
                if v in unsupported:
                    continue
                row = do_call(model, seq_name, len(variants), i + 1, v, cache_key, ik, prompt)
                if is_unsupported_reasoning(row["status"], {"error": {"message": row.get('error') or ''}}):
                    unsupported.add(v)
                cr = row.get("cached_tokens") or 0
                cc = row.get("cache_creation_input_tokens") or 0
                hits.append(f"{v}:rd{cr}/wr{cc}/{row['status']}")
                time.sleep(WAIT_S)
            print(f"     {seq_name}: {' '.join(hits)}", flush=True)

    write_row({"type": "run_complete", "run_id": RUN_ID})
    print(f"[{RUN_ID}] done -> {RAW_PATH}", flush=True)


if __name__ == "__main__":
    main()
