# usedari.com

Standalone Vite/React marketing site for **usedari.com**. It presents Dari to CFOs, CIOs, and AI
transformation leads who need to expand agentic AI across business teams without giving up control
of cost, quality, or adoption.

## Run It

```bash
bun install
bun run dev
```

Open `http://127.0.0.1:5173`, using `127.0.0.1` rather than `localhost` so another worktree on IPv6
cannot silently serve the wrong app.

`/` is the public landing page. Unknown paths render a local development fallback; the production
bucket serves `public/404.html` with a 404 status.

## Claims Ledger — Verify Before Launch

The benchmark comparison links directly to the published Terminal-Bench 2.1 methodology. Cost
ratios are rounded and the page does not present illustrative outputs as customer results.

Do not add SOC 2, SSO/SCIM, on-prem, named customers, public pricing, or a self-serve savings
report without confirming those capabilities first.

## Deploy

`bun run build` writes the static site to `dist/`. Production deployment syncs that directory to
the dedicated `usedari.com` Cloud Storage bucket after its Terraform stack has been applied.
