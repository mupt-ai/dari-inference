import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type {
  RoutingToolSkillDetail,
  RoutingToolSkillItem,
} from "../src/lib/routingToolSkills";

mock.module("@/components/ui/sheet", () => ({
  Sheet: ({ children }: { children: ReactNode }) => <>{children}</>,
  SheetContent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  SheetDescription: ({ children }: { children: ReactNode }) => <p>{children}</p>,
  SheetHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
  SheetTitle: ({ children }: { children: ReactNode }) => <h2>{children}</h2>,
}));
mock.module("@/components/ui/skeleton", () => ({
  Skeleton: () => <span>Loading</span>,
}));
mock.module("@/lib/routingActivitySources", () => ({
  activitySourceProtocolLabel: (source: string) => ({
    openai_chat: "Chat Completions",
    openai_responses: "OpenAI Responses",
    anthropic_messages: "Anthropic Messages",
  })[source] ?? source,
}));
mock.module("@/lib/utils", () => ({
  cn: (...values: Array<string | false | null | undefined>) =>
    values.filter(Boolean).join(" "),
}));
mock.module("@/routes/observability/activityMetrics", () => ({
  formatPercent: (value: number) => `${value * 100}%`,
  formatShortDate: (value: string) => value,
}));
mock.module("@/routes/observability/ToolSkillTrendChart", () => ({
  ToolSkillTrendChart: () => <div>Trend</div>,
}));

const { ToolSkillDetailSheet } = await import(
  "../src/routes/observability/ToolSkillDetailSheet"
);

const item: RoutingToolSkillItem = {
  capability_id: "openai-docs",
  observed_name: "openai-docs",
  uses: 4,
  identity_count: 0,
  top_identity: null,
  latest_at: "2026-08-20T12:00:00Z",
};

const detail: RoutingToolSkillDetail = {
  from_at: "2026-08-20T00:00:00Z",
  to_at: "2026-08-21T00:00:00Z",
  bucket_seconds: 3600,
  mode: "skills",
  item,
  series: [],
  identities: [],
  versions: [{
    version: null,
    uses: 4,
    latest_at: "2026-08-20T12:00:00Z",
  }],
  sources: [
    { source: "skill_command_expansion", uses: 3 },
    { source: "skill_content_injection", uses: 1 },
  ],
  origins: [
    {
      capability_id: "unattributed:name:openai-docs",
      source_protocol: "openai_chat",
      evidence_source: "skill_command_expansion",
      uses: 2,
    },
    {
      capability_id: "claude:name:openai-docs",
      source_protocol: "anthropic_messages",
      evidence_source: "skill_command_expansion",
      uses: 1,
    },
    {
      capability_id: "codex:name:openai-docs",
      source_protocol: "openai_responses",
      evidence_source: "skill_content_injection",
      uses: 1,
    },
  ],
};

test("renders grouped skill origins and hides an all-unversioned section", () => {
  const markup = renderToStaticMarkup(
    <ToolSkillDetailSheet
      mode="skills"
      item={item}
      detail={detail}
      totalUses={4}
      timeRange={{ startMs: 0, endMs: 1 }}
      loading={false}
      error={null}
      open
      onOpenChange={() => undefined}
      triggerRef={{ current: null }}
    />,
  );

  expect(markup).toContain("Skill Origins");
  expect(markup).toContain("unattributed:name:openai-docs");
  expect(markup).toContain("claude:name:openai-docs");
  expect(markup).toContain("codex:name:openai-docs");
  expect(markup).toContain("Chat Completions");
  expect(markup).toContain("Anthropic Messages");
  expect(markup).toContain("OpenAI Responses");
  expect(markup).toContain("Skill Content Injection");
  expect(markup).not.toContain("Observed Versions");
  expect(markup).not.toContain("Unversioned");
});
