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

DesignArena exposes both bare rows and setting-suffixed rows. Under the explicitly
approved September 8, 2026 mapping policy, unclear efforts use `max` as a reviewed
assumption, not a source-confirmed setting. This applies to Opus 5, Sonnet 5,
Sonnet 5.5, Fable 5, Fable 5.1, Fable 5.2, Terra, Luna, Kimi K3, GLM 5.2, GLM 5.3, DeepSeek V4.1 Flash,
DeepSeek V4 Pro 0813, and DeepSeek V4 Flash 0731.
The October 15, 2026 review also confirmed the exact `claude-haiku-5-5`
registry entry and leaderboard row. Its bare ID maps to `max` under the same
reviewed assumption; DesignArena does not publish its effort. Deprecated
Haiku 4.5 remains unmapped.
Treat rows that differ only by inference setting as the same model
family. The September 8, 2026 API review confirmed `gpt-5.6-sol-xhigh` in all
eight configured categories; it maps separately from the existing medium row.
Astra's bare ID maps to `xhigh`, explicitly stated in its model page and public
`/api/registry` display name. Sol's bare ID remains `medium` and its distinct
`-xhigh` ID remains `xhigh`; explicit source settings take precedence over the
`max` assumption. Keep this policy local to reviewed DesignArena aliases, not
a fallback for other sources or unknown model identities.
Muse Spark 1.2 does not support a `max` level, so its bare ID maps to
`xhigh`, its highest supported level, as the same class of reviewed assumption.
Muse Spark 1.3's rows state their settings explicitly in the display names:
`muse-spark-1.3` ("Muse Spark 1.3 (xhigh)") maps to `xhigh` and
`muse-spark-1.3-max` ("Muse Spark 1.3 Max") maps to `max`, mirroring Sol's
setting-suffixed split.
The September 14, 2026 API review confirmed the DeepSeek rows: DesignArena's
bare `deepseek-v4-pro` row (display name "DeepSeek-V4-Pro") is the only pro row
and tracks the current pro release, which is the 0813 snapshot in the catalog;
`deepseek-v4-flash-0731` matches the dated catalog snapshot exactly. The bare
`deepseek-v4-flash` row is left unmapped because it is ambiguous between the
0731 snapshot and the superseding V4.1 Flash lineage. On October 19, 2026, the
live registry and leaderboard returned distinct `deepseek-v4-1-flash` and
`deepseek-v4-1-flash-1017` rows; only the explicitly dated row maps to the
1017 catalog model. GLM 5.3 is registered on
DesignArena (display name "GLM-5.3") but had no leaderboard rows in the
configured categories at review time; the alias is mapped so scores flow when
rows appear. GLM 5.3 Flash, Grok 4.6, and Grok 4.7 are not registered on
DesignArena.
New agent/product, image, video, and slide categories need a separate harness
and modality review before being treated as base-model scores.

## Intentionally unmapped rows

Many DesignArena `modelId` values are anonymous arena codenames (for example
`yoda`, `coconut`, `evergreen`, `radon`, `camellia`, `riftrunner`) or models not
in the built-in Dari router catalog. They are left unmapped and reported as
`unmapped_labels` on each sync so newly released named models can be mapped
through code review.
