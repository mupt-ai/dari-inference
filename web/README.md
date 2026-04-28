# web

Authed dashboard at `app.dari.dev`. Vite + React + shadcn.

```bash
bun install
cp .env.example .env        # VITE_API_URL can stay empty for local proxying
bun dev                      # http://localhost:5173
bun run typecheck
bun run build
```

Auth flow: the dashboard fetches `/v1/auth/config` from the API, builds a
Supabase client from the returned URL + publishable key, and runs the
standard `@supabase/supabase-js` PKCE OAuth flow. Local sign-in redirects to
`window.location.origin + "/auth/callback"`, so add the localhost web origin
shown by Vite/Compose to Supabase's allowed redirect URLs. The resulting
access token is the Bearer for every API call.
