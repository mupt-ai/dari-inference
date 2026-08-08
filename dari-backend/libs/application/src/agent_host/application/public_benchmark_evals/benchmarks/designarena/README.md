# DesignArena

DesignArena is a crowdsourced head-to-head arena where voters pick the better
generated output from two models. Each category ranks models by Bradley-Terry
Elo computed from pairwise votes.

Dari ingests the **text/code LLM categories** from DesignArena's `arenaType:
"models"` leaderboards. Image generation, video generation, TTS, and the
`agents` arena (which ranks agent products rather than base LLMs) are not
ingested because Dari does not route those models.

## Categories

| Eval ID | Category key | Leaderboard page | What it ranks |
|---|---|---|---|
| `evl_public_designarena_ui_components` | `uicomponent` | `/leaderboard/ui-components` | Individual reusable UI components (buttons, forms, cards, modals) |
| `evl_public_designarena_website` | `website` | `/leaderboard/website` | Full-page website designs |
| `evl_public_designarena_data_viz` | `dataviz` | `/leaderboard/data-viz` | Data visualizations and charts |
| `evl_public_designarena_game_dev` | `gamedev` | `/leaderboard/game-dev` | Browser games |
| `evl_public_designarena_3d_design` | `3d` | `/leaderboard/3d-design` | 3D models and environments |
| `evl_public_designarena_svg` | `svg` | `/leaderboard/svgs` | SVG artwork and vector graphics |
| `evl_public_designarena_ascii` | `ascii` | `/leaderboard/ascii` | ASCII art and text-based designs |
| `evl_public_designarena_code_overall` | `allcategories` | `/leaderboard/code` | Overall frontend code rollup across all categories above |

## Fetching

Unlike the other sources, DesignArena does not expose GET-able leaderboard HTML.
The Next.js client fetches data from a public JSON endpoint:

```text
POST https://www.designarena.ai/api/leaderboard
Content-Type: application/json

{"arenaType": "models", "category": "<category-key>"}
```

The response is:

```json
{
  "success": true,
  "arenaType": "models",
  "category": "uicomponent",
  "metadata": {"lastUpdateTime": "...", "totalVotes": 74127},
  "data": [
    {"modelId": "gpt-5.6-sol", "wins": 157, "losses": 77, "battles": 234,
     "winRate": 67.1, "elo": 1408, "btStdErr": null, "avgGenerationTimeMs": 558327}
  ]
}
```

The registry config keeps the human-facing `source_url` pointed at each
leaderboard page and carries the POST request shape (method, body, headers, and
the API URL) in `fetch_request`. The service layer issues the POST to the API
URL and hands the JSON response text to the shared extractor. The endpoint
rejects GET with 405; a same-site Referer header matching the leaderboard page
is included to match the browser client. No bot protection is present on the API
path.

## Extraction

- Score field: `elo`. Higher is better.
- One row per upstream `modelId`. DesignArena does not publish per-row reasoning
  settings, so each reviewed alias maps a Dari model slug at one exact reasoning
  level to the upstream `modelId`.
- The extractor rejects `success: false` (no `data` array) and malformed JSON by
  returning no results; the service layer raises a sync error when no mapped
  rows are produced.

## Model mappings

All eight evals share a single `source_wide` mapping file because they rank the
same set of upstream `modelId` values. A model that does not appear in a given
category simply produces no score row for that eval; the mapping is not
duplicated per category.

## Score range

Elo is unbounded in principle but in practice stays within a few hundred points
of the 1200 baseline DesignArena shares with other Elo arenas. Every eval is
configured with `min_score=0`, `max_score=3000` to keep the scorecard range
permissive without inviting nonsensical values.

## Settings handling

DesignArena exposes one row per model with no inference-setting suffix. Mapped
models record the reasoning level Dari would use by default for that model
family. Treat rows that differ only by inference setting as the same model
family; if DesignArena later adds setting-suffixed rows, add distinct aliases
per reasoning level under the same slug rather than collapsing them.

## Intentionally unmapped rows

Many DesignArena `modelId` values are anonymous arena codenames (for example
`yoda`, `coconut`, `evergreen`, `radon`, `camellia`, `riftrunner`) or models not
in the built-in Dari router catalog. They are left unmapped and reported as
`unmapped_labels` on each sync so newly released named models can be mapped
through code review.
