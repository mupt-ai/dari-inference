# Vals AI Benchmarks

Current public benchmark IDs:

- `evl_public_vals_corp_fin_v2`
- `evl_public_vals_gpqa`
- `evl_public_vals_live_code_bench`
- `evl_public_vals_mmlu_pro`
- `evl_public_vals_medcode`
- `evl_public_vals_medscribe`
- `evl_public_vals_tax_eval_v2`
- `evl_public_vals_legal_bench`
- `evl_public_vals_mmmu_pro`
- `evl_public_vals_mortgage_tax`
- `evl_public_vals_swe_bench_verified`
- `evl_public_vals_vibe_code_bench`
- `evl_public_vals_terminal_bench_2_1`
- `evl_public_vals_finance_agent_v2`

Sources:

- `https://www.vals.ai/benchmarks/corp_fin_v2`
- `https://www.vals.ai/benchmarks/gpqa`
- `https://www.vals.ai/benchmarks/lcb`
- `https://www.vals.ai/benchmarks/mmlu_pro`
- `https://www.vals.ai/benchmarks/medcode`
- `https://www.vals.ai/benchmarks/medscribe`
- `https://www.vals.ai/benchmarks/tax_eval_v2`
- `https://www.vals.ai/benchmarks/legal_bench`
- `https://www.vals.ai/benchmarks/mmmu`
- `https://www.vals.ai/benchmarks/mortgage_tax`
- `https://www.vals.ai/benchmarks/swebench`
- `https://www.vals.ai/benchmarks/vibe-code`
- `https://www.vals.ai/benchmarks/terminal-bench-2-1`
- `https://www.vals.ai/benchmarks/fabv2`

Extraction:

1. Fetch the Vals AI benchmark HTML.
2. Read `benchmarkViewUrl` from the `BenchmarkViewLoader` Astro island and
   fetch that content-hashed `benchmark_view_*.json` asset. The inline chart
   islands carry only a compact projection without the effort fields.
3. Read `tasks.overall` from the JSON.
4. Match Dari model slugs through the source-reported and reviewed static
   aliases in `model-mappings.json`.
5. For source-reported aliases, read the exact thinking level from the row's
   `reasoning_effort`, then `compute_effort`; treat `none` or
   `reasoning: false` as `off`. Static aliases carry the reviewed level from
   the mapping file.
6. Use each matched row's `accuracy` field as the score. Store the published
   `cost_per_test` (USD per task) when numeric and nonnegative; never infer it
   from token pricing.
7. Use `metadata.updated` as the source row date when present.
8. Skip models with no explicit alias, no matching upstream row, no numeric
   `accuracy`, or no exact source-reported thinking level.

Score semantics:

- Vals AI benchmark scores configured here are 0-100 percentages, higher is
  better.

Caveats:

- Do not map `openai/gpt-5.5-pro` through `openai/gpt-5.5`; those are distinct
  model slugs for router coverage.
- Dated rows are mapped to the same public model slug only when they are the
  same model family and publish a thinking level supported by that catalog
  model.
- Deprecated Haiku 4.5 rows remain unmapped. Haiku 5.5 maps through its exact
  `anthropic/claude-haiku-5-5` source-reported alias. The October 15, 2026
  review found 18 configured benchmarks with numeric accuracy and
  `compute_effort: max`; missing rows or effort remain skipped rather than
  inheriting that setting.
- DeepSeek V4.1 Flash 1017 maps through its exact
  `deepseek/deepseek-v4.1-flash-1017` source-reported alias; the earlier V4
  Flash snapshot remains a distinct deprecated catalog model.
- GPT-4.1 Mini is statically mapped to `off`: the model does not perform a
  reasoning step, so Vals' reported `high` value is not a valid thinking level
  for that model.
- Vals currently reports GPT-5.5 as `xhigh` across the mapped suite except
  Terminal-Bench 2.1, where the row reports `high`. The extractor preserves
  that per-benchmark difference rather than assigning one source-wide level.
- The SWE-Bench Verified, Terminal-Bench 2.1, and Vibe Code rows run through
  Factory are mapped to Factory's documented GPT-5 default of `medium`.
- Current Claude Code Opus 4.8 and Sonnet 4.6 harness rows are mapped to the
  documented Claude Code default of `high`. The direct Vals model rows keep
  their source-reported levels as separate score rows.
- Claude Sonnet 5.5 maps through its exact `anthropic/claude-sonnet-5-5`
  source-reported alias and keeps each row's source-reported effort.
- Vals' direct GPT-6 Astra rows report `reasoning_effort: max` and map
  source-wide through the exact `openai/gpt-6-astra` alias.
- Vals' direct Claude Sonnet 5 rows report `compute_effort: max`; they map
  source-wide through the source-reported alias. MedCode currently has no
  Sonnet 5 row.
- Claude Opus 5 and 5.5 use the source-reported effort, never a source-wide
  `high` override. Opus 5.5 currently reports `max` on Finance Agent v2,
  MedCode, MedScribe, and Vibe Code Bench, and `high` on Terminal-Bench 2.1.
  Rows that omit effort remain skipped.
- Claude Fable 5.1 maps through its exact Vals model ID. Current direct rows
  report `compute_effort: max`, except Terminal-Bench 2.1, which reports
  `compute_effort: high`; the extractor preserves that per-benchmark difference.
- Claude Fable 5.2 maps through its exact `anthropic/claude-fable-5-2` Vals
  model ID. The November 12, 2026 review found eight configured benchmarks
  with direct rows, all reporting `high`.
- GPT-6.2 Astra and GPT-6.2 Sol map through their exact `openai/gpt-6.2-astra`
  and `openai/gpt-6.2-sol` Vals model IDs. The November 17, 2026 review found
  scored rows only on Vibe Code Bench, with no `compute_effort` reported. The
  separate `openai/gpt-6.2-astra-law` ("Astra for Law") model is not mapped.
- Terminal-Bench 2.1's Fable 5 row is mapped to `max`, matching the same exact
  Vals model ID on every other current Vals benchmark.
- Vals' direct `zai/glm-5.3` rows report `reasoning_effort: max` and map
  source-wide to `zai-org/GLM-5.3`.
- Vals' direct `grok/grok-4.6` rows report `reasoning_effort: high` and map
  source-wide to `xai/grok-4.6`. Grok 4.6 is currently absent from MMMU Pro,
  CyberBench, ProgramBench, SREBench, Vals Multimodal Index, and Web Search.
- Vals' direct `grok/grok-4.7` rows report `reasoning_effort: high` and map
  source-wide to `xai/grok-4.7`.
- GPT-5.5 Codex harness rows remain unmapped because an unpinned Codex run can
  choose task-dependent reasoning settings and Vals does not publish the
  selected effort.
- Some Vals pages have lower strict coverage than their apparent family
  coverage because they list older or adjacent model variants. Keep those rows
  unmapped unless the upstream slug clearly identifies the same exposed router
  model.
- Adding a router model to a benchmark means updating `model-mappings.json`
  through code review and running a sync.

## September 8, 2026 Coverage Review

The live benchmark catalog and full Astro leaderboard payloads were inspected,
not just existing aliases. Additional registered boards: BioMysteryBench, Code
Migration, CyberBench, Excel Modeling Benchmark, Harvey's Legal Agent Benchmark,
IOI, Legal Research, ProgramBench, ProofBench v1.1, Public Benefits Bench,
SAGE, SkillsBench, SREBench, Tax Agent Bench, Vals Index, Vals Multimodal Index,
and Web Search. All use `tasks.overall`'s `accuracy` scalar as published
on a 0–100 scale, higher is better. Composite indices retain their published
score, not an assertion that they measure literal task accuracy. ProgramBench
uses overall resolved, not the partial/raw-pass-rate view. Web Search retains
native-search rows; distinct `-exa` harness rows are not aliased to those rows.

GLM 5.3 Flash now has a source-reported alias. The Time Horizon Index is not
ingested as a percentage, and the superseded Public Benefits v1 board is not
added alongside v1.1. Legacy boards without current catalog model rows remain
excluded. Source URLs and registered IDs are in `../registry.py`.
