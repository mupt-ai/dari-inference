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
2. Decode the embedded Astro island `props` payload containing `benchmarkView`.
3. Read `benchmarkView.default.tasks.overall`.
4. Match Dari model slugs through admin-managed source-wide aliases in the
   `public_benchmark_model_aliases` table.
5. Use each matched row's `accuracy` field as the score.
6. Use `metadata.updated` as the source row date when present.
7. Skip models with no explicit alias, no matching upstream row, or no
   numeric `accuracy`.

Score semantics:

- Vals AI benchmark scores configured here are 0-100 percentages, higher is
  better.

Caveats:

- Do not map `openai/gpt-5.5-pro` through `openai/gpt-5.5`; those are distinct
  model slugs for router coverage.
- Dated rows such as `openai/gpt-4.1-mini-2025-04-14` are mapped to the same
  public model slug when they are the same model family.
- Setting or harness variants such as `high`, `thinking`, or
  `exp-03-25` are mapped only where reviewed explicitly.
- Some Vals pages have lower strict coverage than their apparent family
  coverage because they list older or adjacent model variants. Keep those rows
  unmapped unless the upstream slug clearly identifies the same exposed router
  model.
- Model aliases are admin-managed database state. Adding a router model to a
  benchmark means creating an alias via the admin API and running a sync.
