# web

Authed dashboard at `app.dari.dev`. Vite + React + shadcn.

Use root Compose for local app work:

```bash
# From the monorepo root; API and routing use same-origin proxies by default.
docker compose up -d --build postgres db-migrate api web routing
docker compose port web 5173
```

For checks from `dari-frontend/`, build the local router package before installing
web dependencies so preview imputation matches hosted routing:

```bash
(cd ../dari && bun install --frozen-lockfile && cd packages/router && bun run build)
bun install --frozen-lockfile
bun run typecheck
bun run test
bun run build
```

## Test tiers

- `bun run test` runs the fast Bun unit and static-render tests in `tests/`.
- `bun run test:browser` starts an isolated Docker Compose stack and runs the
  Playwright critical-flow smoke tests. Install Chromium once with
  `bunx playwright install chromium` before the first local run.

The browser runner creates a temporary signed test session through a local
Supabase-compatible issuer. The real API verifies its JWT through OIDC/JWKS and
all application requests use the normal authenticated HTTP routes. The test
issuer exists only in the runner and is never wired into production services.

Playwright writes failure traces, screenshots, and videos to
`browser-test-results/`, with an HTML report in `playwright-report/`.

Auth flow: the dashboard fetches `/v1/auth/config` from the API, builds a
Supabase client from the returned URL + publishable key, and supports Google
OAuth plus Supabase email magic links. Local sign-in redirects to
`window.location.origin + "/auth/callback"`, so add the localhost web origin
shown by Vite/Compose to Supabase's allowed redirect URLs. The resulting
access token is the Bearer for every API call. After sign-in, `/v1/me/bootstrap`
returns the user's platform access status. Users with `pending` access see the
waitlist screen until a platform admin grants access.

`dari auth login` opens this same `/login` page with loopback callback params.
After web sign-in, the app asks the API for a short-lived one-time CLI auth code
and redirects only that code back to the local CLI callback. Set
`DARI_WEB_APP_URL` on the API so CLI login knows which web origin to open.
