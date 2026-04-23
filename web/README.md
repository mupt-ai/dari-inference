# web

Authed dashboard at `app.dari.dev`. Vite + React + shadcn.

```bash
bun install
cp .env.example .env        # edit VITE_API_URL if pointing at local backend
bun dev                      # http://localhost:5173
bun run typecheck
bun run build
```

Auth flow: the dashboard fetches `/v1/auth/config` from the API, builds a
Supabase client from the returned URL + publishable key, and runs the
standard `@supabase/supabase-js` PKCE OAuth flow. The resulting access
token is the Bearer for every API call.
