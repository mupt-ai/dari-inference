import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";

import type { EvalSummary } from "../src/lib/auth";

const coverage = await import("../src/lib/evalScoreCoverage");
const scoreRange = await import("../src/lib/evalScoreRange");
const reasoning = await import("../src/lib/reasoning");
const routerModels = await import("../src/routes/routerModels");

mock.module("@/components/EvalFormSections", () => ({
  HelpTooltip: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
mock.module("@/components/ui/checkbox", () => ({
  Checkbox: () => <input type="checkbox" />,
}));
mock.module("@/components/ui/input", () => ({
  Input: () => <input />,
}));
mock.module("@/components/ui/tooltip", () => ({
  TooltipProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  Tooltip: ({ children }: { children: ReactNode }) => <>{children}</>,
  TooltipTrigger: ({ children }: { children: ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
mock.module("@/lib/evalScoreCoverage", () => coverage);
mock.module("@/lib/evalScoreRange", () => scoreRange);
mock.module("@/lib/reasoning", () => reasoning);
mock.module("@/routes/routerModels", () => routerModels);
mock.module("@/hooks/useEvalScoreCoverage", () => ({
  useEvalScoreCoverage: () => ({
    scoreCoverage: {
      evl_public: [
        { modelId: "anthropic/claude-opus-5", thinkingLevel: null, score: 71 },
      ],
    },
    imputationReferences: [],
    error: null,
  }),
}));

const { RouterEvalChecklist } = await import("../src/components/RouterEvalChecklist");

const evals: EvalSummary[] = [{
  id: "evl_public",
  name: "Public Benchmark",
  description: null,
  min_score: 0,
  max_score: 100,
  source_name: null,
  source_url: null,
  organization_id: null,
  created_by_user_id: null,
  row_count: 1,
  models: [],
  created_at: "2026-09-27T00:00:00Z",
  updated_at: "2026-09-27T00:00:00Z",
  deleted_at: null,
}];

test("shows predecessor-estimated scores and their source in the benchmark preview", () => {
  const html = renderToStaticMarkup(
    <RouterEvalChecklist
      evals={evals}
      value={[]}
      onChange={() => {}}
      organizationId="org_1"
      modelThinkingLevels={{ "anthropic/claude-opus-5-5": ["high"] }}
      evalScoreImputation
      onEvalScoreImputationChange={() => {}}
    />,
  );

  expect(html).toContain("≈71");
  expect(html).toContain("Estimated from anthropic/claude-opus-5");
});
