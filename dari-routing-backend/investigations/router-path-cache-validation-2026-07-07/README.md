# Router/Pi-Path Cache Validation (2026-07-07)

End-to-end follow-up to the provider-direct investigations
(`../reasoning-cache-2026-07-06/`, `../provider-cache-confirmation-2026-07-07*/`),
run through the LOCAL Dari routing runtime so that pi-ai prepares every provider
payload and the cache key comes from the router's `conversationId -> sessionId`
path. Answers: (1) do pi-ai/Dari reasoning-level gates match live provider
accept/rejects, and (2) does cache identity (effort-keyed vs shared) reproduce
under Pi's payload serialization. See `findings.md` for verdicts.

Setup: local Compose stack (`api` + `routing` rebuilt at branch head), five
single-model heuristic routers (BYOK), ~5k-token byte-stable prompts, per-run
salts for prefix isolation. `gpt-5.5-pro` and Nemotron excluded by instruction.

Scripts:
- `scripts/meta_audit.ts` — offline diff of pi-ai `supportedThinkingLevels` +
  Dari `effectiveReasoningForModel` vs the live accept/reject table
  (run from `dari-routing-backend/` with `bun run`).
- `scripts/e2e_driver.py` — fixed-repeat sequences + metadata-gate E2E checks
  (gpt-4.1-mini `low` -> Dari 400; nano `minimal` -> provider 400 passthrough).
- `scripts/e2e_extend.py` — extension-mode sequences (stable conversation, the
  mode that actually exercises OpenAI/Fireworks cache keys through the router).

Reproduce: `source` the local stack env (DARI_API_URL / ROUTING_URL /
ROUTING_API_KEY / ROUTER_RPATH_*), then `python3 scripts/e2e_driver.py` and
`python3 scripts/e2e_extend.py`.

Headline results: OpenAI effort-keyed and Fireworks shared reproduce exactly
through the router; **Haiku flips to effort-keyed in production** because Pi
places `cache_control` on message blocks (thinking changes invalidate message
breakpoints); `minimal` is over-exposed in metadata for OpenAI reasoning models
and Fireworks (provider 400 passes through instead of a Dari-side 400);
identical-repeat requests rotate `conversationId`, so only *extending*
conversations warm OpenAI/Fireworks caches through the router.
