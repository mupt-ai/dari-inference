# V1 API Route Boundaries

Keep the route tree split by product surface:

- `routing/` and `evals/` are the Dari Router surface.
- `auth/`, `organizations/`, `billing/`, `credentials/`, `costs/`, and `admin/` are shared platform/account surfaces.

Do not mix surfaces: new router routes belong under `routing/`, and shared account routes stay at the platform level. Public paths can stay under `/v1/...`; the package boundary is for code ownership and coupling.
