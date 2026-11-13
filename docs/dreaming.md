# Dreaming

Hosted Dari only. Each user gets a **dreamer**: a cloud sandbox that works on their behalf, at first by spending subscription quota that would otherwise reset unused, and by reading their traces to find ways to use less.

## The dreamer

- **One per user per organization**, on Daytona. Starting it creates an ephemeral sandbox (Daytona deletes it when it stops). It stops after 30 idle minutes, or 12 hours regardless.
- **Persistent home.** `/home/daytona/dreamer` is the user's directory (`organizations/<org>/users/<user>`) on one shared Daytona volume, `dari-dreamers`. The volume is S3-backed: files can be written whole and deleted, but not appended to or edited in place, so git repositories can't live there. Agents work on local disk and copy results home. A shared volume with a directory per user, rather than one volume per user, avoids Daytona's 100-volume limit per organization.
- **Only Dari credentials.** Each start mints a `dreamer` API key, and each stop revokes it; it also expires with the sandbox. The key:
  - routes model calls through the organization's routers on the user's subscriptions (accepted wherever a routing key is);
  - reads the user's own conversations: the five Activity conversation routes, scoped by `attributed_user_id`, even when the user isn't an org admin;
  - is rejected everywhere else, including the dreamer routes themselves.

  It is never listed under API Keys, and the key-creation API can't mint one.
- The sandbox env sets `DARI_API_URL`, `DARI_API_KEY`, `DARI_ROUTING_URL`, `DARI_DREAMER_HOME`, and points Claude Code (`ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN`) and OpenAI-compatible clients at Dari routing.

| Surface | Status | Start | Stop | Run a command |
| --- | --- | --- | --- | --- |
| API (`/v1/organizations/{org}/dreamer`) | `GET` | `POST /start` | `POST /stop` | `POST /run` |
| CLI | `dari dreamer status` | `dari dreamer start` | `dari dreamer stop` | `dari dreamer run -- CMD` |
| Dashboard (Subscriptions & Keys) | Dreamer panel | Start | Stop | none |

## Configuration

`DAYTONA_API_KEY` turns the dreamer on. `PUBLIC_API_BASE_URL` and `DARI_ROUTING_URL` are then required, and the sandbox, outside Dari's network, uses them to reach Dari. Prod already sets both to public URLs. Locally, `DARI_ROUTING_URL` defaults to the in-Compose `http://routing:8080`; point it at a tunnel to try the dreamer. Without the key the routes answer 503.

## Not built yet

- **Drain scheduling.** Usage windows are already on each subscription credential (`safe_metadata.usage_windows`). The rule carries over from the first prototype: drain the weekly window in the 12 hours before it resets, while it is under 95% used. The scheduler and job queue that start the dreamer and hand it work are still to come.
- **The trace swarm.** Analysts in the dreamer read conversations with the dreamer key and propose savings; an applier acts on the safe ones.
- **GitHub credentials,** so the dreamer can work on repositories.

## Release

The migration only widens the `key_type` check, but the release still has a sequencing hazard. The revision still serving during a deploy (or after a rollback) fails to list API keys once a `dreamer` row exists: its validator rejects the type. Ship as two releases:

1. The migration, plus code that tolerates and hides dreamer keys.
2. Minting.
