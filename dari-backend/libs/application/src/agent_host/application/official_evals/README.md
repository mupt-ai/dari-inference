# Official Eval Catalog

`catalog.json` is Dari's reviewed, read-only dataset of benchmark results reported by model companies for their own models. These are transcriptions, not evals rerun by Dari.

## Curation Rules

- Accept only a model owner's first-party report or system card. A competitor row in another company's table is not first-party evidence for that model.
- Use the exact canonical model slug from `config/router-model-catalog.json`.
- Preserve the report's benchmark name, version, score unit, tools setting, and harness where stated.
- Preserve the report's inference setting verbatim in `published_inference_setting`.
- Set `thinking_level` only when the report establishes an exact Dari-supported level. Do not infer a level from words such as "thinking" or from an unstated default.
- Keep every supported model in `coverage`. Use `no_official_report_found` when review finds no qualifying result.
- Never add Vals, Artificial Analysis, Scale AI, DesignArena, or another third-party leaderboard to this catalog. Those sources remain in the separate legacy public-benchmark pipeline.

## Updating

1. Review the model owner's latest official release page or system card.
2. Transcribe only the owner's rows and retain the official URL. Inspect embedded chart data when a report renders results interactively rather than as visible HTML tables.
3. Update `coverage` and `observations` in `catalog.json`.
4. Run `uv run pytest tests/application/test_official_evals.py -q` from `dari-backend/`.
