import type { EvalSummary } from "@/lib/auth";

export type RouterWorkloadPresetId = "coding" | "visual" | "general";

export type RouterWorkloadPreset = {
  id: RouterWorkloadPresetId;
  label: string;
  description: string;
  evalIds: readonly string[];
};

export const ROUTER_WORKLOAD_PRESETS: readonly RouterWorkloadPreset[] = [
  {
    id: "coding",
    label: "Coding",
    description: "Software engineering, terminal work, and code generation.",
    evalIds: [
      "evl_public_vals_swe_bench_verified",
      "evl_public_vals_terminal_bench_2_1",
      "evl_public_vals_live_code_bench",
      "evl_public_vals_vibe_code_bench",
      "evl_public_swe_atlas_refactoring",
      "evl_public_swe_atlas_tw",
    ],
  },
  {
    id: "visual",
    label: "Visual / Computer Use",
    description: "Interfaces, websites, visual reasoning, and computer interaction.",
    evalIds: [
      "evl_public_hil",
      "evl_public_vals_mmmu_pro",
      "evl_public_designarena_ui_components",
      "evl_public_designarena_website",
      "evl_public_designarena_data_viz",
      "evl_public_designarena_code_overall",
    ],
  },
  {
    id: "general",
    label: "General Work",
    description: "A broad mix of reasoning, instructions, tools, and professional tasks.",
    evalIds: [
      "evl_public_aa_intelligence_index",
      "evl_public_aa_ifbench",
      "evl_public_aa_apex_agents",
      "evl_public_aa_long_context_reasoning",
      "evl_public_mcp_atlas",
    ],
  },
];

export function evalIdsForWorkloadPreset(
  presetId: RouterWorkloadPresetId,
  evals: readonly EvalSummary[],
): string[] {
  const availableIds = new Set(evals.map((item) => item.id));
  const preset = ROUTER_WORKLOAD_PRESETS.find((item) => item.id === presetId);
  return preset?.evalIds.filter((id) => availableIds.has(id)) ?? [];
}

export function evalNamesForIds(
  evalIds: readonly string[],
  evals: readonly EvalSummary[],
): string[] {
  const namesById = new Map(evals.map((item) => [item.id, item.name]));
  return evalIds.map((id) => namesById.get(id) ?? id);
}
