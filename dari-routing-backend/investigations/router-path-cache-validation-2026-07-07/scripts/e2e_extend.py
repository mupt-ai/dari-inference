#!/usr/bin/env python3
"""
Extension-mode router-path cache test.

Identical-repeat requests rotate conversationId (prefix entries only match when
a request EXTENDS the prior chain), which rotates Pi sessionId and therefore
OpenAI prompt_cache_key / Fireworks affinity keys. Real agent traffic extends
conversations, so this driver does too:

  turn1: [user BIGPROMPT]                          (anchor effort)
  turn2: turn1 + assistant reply + tiny user msg   (anchor)
  turn3: extend                                    (anchor)
  turn4: extend                                    (CROSS effort, first ever)
  turn5: extend                                    (anchor)
  turn6: extend                                    (CROSS again)

With stable conversation/prefix reuse, the provider cache key stays stable and
cached-token counters in the stored routing rows classify cache identity
through the REAL router/Pi path.
"""
import json
import os
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(os.path.dirname(HERE), "results")
RUN_ID = "rpath-extend-" + datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
RAW = os.path.join(RESULTS, RUN_ID + ".jsonl")

API = os.environ["DARI_API_URL"]
ROUTING = os.environ["ROUTING_URL"]
RKEY = os.environ["ROUTING_API_KEY"]
AKEY = os.environ.get("DARI_API_KEY", "dari_test")
WAIT = 6.0

PREFIX = "\n".join(
    f"Extension-mode router cache validation stable line {i:03d}: byte-identical text used to "
    f"warm the provider cache through Dari conversation prefix reuse and pi-ai session keys."
    for i in range(1, 151)
)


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


def get(url, headers, timeout=60):
    req = urllib.request.Request(url, method="GET")
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def run(label, router_id, model_label, anchor, cross, salt):
    variants = [anchor, anchor, anchor, cross, anchor, cross]
    messages = [{"role": "user", "content": f"Salt {RUN_ID}:{salt}\n{PREFIX}\nReply with exactly: OK."}]
    conv = None
    print(f"\n== {label}: extend-mode {' -> '.join(variants)} ==", flush=True)
    for i, v in enumerate(variants):
        body = {"model": "dari/routing", "messages": list(messages)}
        if not model_label.startswith("anthropic/"):
            body["max_tokens"] = 512
        if v != "omitted":
            body["reasoning_effort"] = v
        st, hdrs, js = post(f"{ROUTING}/{router_id}/chat/completions",
                            {"authorization": f"Bearer {RKEY}"}, body)
        conv_now = hdrs.get("X-Dari-Conversation-Id")
        stable = "same-conv" if (conv is None or conv_now == conv) else "CONV-CHANGED"
        conv = conv or conv_now
        u = js.get("usage") or {}
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
        reply = ""
        try:
            reply = js["choices"][0]["message"]["content"] or "OK"
        except Exception:
            reply = "OK"
        err = None if 200 <= st < 300 else json.dumps(js.get("error") or js)[:300]
        row = {"type": "call", "run_id": RUN_ID, "timestamp": datetime.now(timezone.utc).isoformat(),
               "transport": "router_pi_path_extend", "router_id": router_id, "model_id": model_label,
               "sequence_name": label, "sequence_step": i + 1, "sequence_length": len(variants),
               "variant": v, "conversation_id": conv_now, "conversation_stable": stable,
               "status": st, "error": err, "body_usage": u, "source_agent": "main-fable"}
        write_row(row)
        print(f"  turn{i+1} {v:<8} status={st} conv={str(conv_now)[:8]} {stable} "
              f"prompt={u.get('prompt_tokens')} cached(body)={cached} "
              f"{('ERR ' + str(err)[:120]) if err else ''}", flush=True)
        # extend: append assistant reply + tiny new user line (byte-stable per turn index)
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": f"Continue step {i + 2}. Reply with exactly: OK."})
        time.sleep(WAIT)


def fetch(label, router_id, n):
    js = get(f"{API}/v1/organizations/current/routers/{router_id}/requests",
             {"authorization": f"Bearer {AKEY}"})
    rows = (js.get("requests") or js.get("items") or js)[:n]
    print(f"\n-- stored rows {label} (newest {n}, oldest first) --", flush=True)
    for r in reversed(rows):
        prov = (r.get("provider") or {}).get("usage") or {}
        rec = {"type": "stored_row", "run_id": RUN_ID, "router_label": label,
               "status": r.get("status"), "selected_model": r.get("selected_model"),
               "received_at": r.get("received_at"),
               "prefix_match_depth": r.get("prefix_match_depth"),
               "prefix_warm_tokens": r.get("prefix_warm_tokens"),
               "in": prov.get("input_tokens"), "rd": prov.get("cache_read_tokens"),
               "wr": prov.get("cache_write_tokens"), "out": prov.get("output_tokens")}
        write_row(rec)
        print(f"  {rec['received_at']} status={rec['status']} in={rec['in']} rd={rec['rd']} "
              f"wr={rec['wr']} out={rec['out']} prefix_depth={rec['prefix_match_depth']} "
              f"warm={rec['prefix_warm_tokens']}", flush=True)


def main():
    nano = os.environ["ROUTER_RPATH_NANO"]
    glm = os.environ["ROUTER_RPATH_GLM"]
    write_row({"type": "run_start", "run_id": RUN_ID})
    print(f"[{RUN_ID}] -> {RAW}", flush=True)
    run("nano-extend", nano, "openai/gpt-5.4-nano", "omitted", "high", "nano-ext")
    run("glm-extend", glm, "fireworks/zai-org/GLM-5.2", "omitted", "high", "glm-ext")
    fetch("nano-extend", nano, 6)
    fetch("glm-extend", glm, 6)
    write_row({"type": "run_complete", "run_id": RUN_ID})
    print(f"[{RUN_ID}] done", flush=True)


if __name__ == "__main__":
    main()
