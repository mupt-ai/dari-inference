# MCP Atlas

Current public benchmark ID:

`evl_public_mcp_atlas`

User-facing display name:

`MCP Atlas`

Source:

`https://labs.scale.com/leaderboard/mcp_atlas`

Extraction:

1. Fetch the Scale Labs leaderboard HTML.
2. Decode the embedded Next.js `entries` payload.
3. Match Dari/Pi model slugs through explicit aliases in `model_aliases.py`.
4. Use `score` as the 0-100 score.
5. Ignore confidence intervals for now.
6. Use `createdAt` as the source row date.
7. Skip models with no explicit alias or no matching upstream row.

Caveats:

- Rows with `(max)`, `(high)`, `(thinking)`, or `(xhigh)` are treated as setting
  variants for the same model family, and the strongest reviewed setting is
  mapped.
- Do not map true model variants that are not exposed by the router catalog. For
  example, `o3-pro` is not mapped to `o3`, and `gemini-3-flash-preview` is not
  mapped to `gemini-3.5-flash`.
