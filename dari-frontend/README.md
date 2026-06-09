# web

Authed dashboard at `deploy.dari.dev`. Vite + React + shadcn.

```bash
bun install
cp .env.example .env        # VITE_API_URL can stay empty for local proxying
# Set VITE_ROUTING_URL if you want router chat-completions snippets locally.
bun dev                      # http://localhost:5173
bun run typecheck
bun run build
```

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
