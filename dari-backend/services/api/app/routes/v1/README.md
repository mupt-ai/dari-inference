# V1 API Route Boundaries

Keep the route tree split by product surface:

- `routing/` and `evals/` are the Dari Router surface.
- `auth/`, `organizations/`, `billing/`, `credentials/`, `costs/`, and `admin/` are shared platform/account surfaces.
- `agent_runtime/` is the hosted-agent compatibility surface for Flue deployment and sessions. It owns source snapshots, agents/versions, sessions, messages, files, storage bindings, and session batches.

Do not add new router or platform routes under `agent_runtime/`. Do not add new hosted-agent routes next to the router/platform modules unless the public URL truly belongs to another surface. Public paths can stay under `/v1/...`; the package boundary is for code ownership and coupling.
