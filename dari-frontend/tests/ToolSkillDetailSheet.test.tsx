import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type {
  RoutingToolSkillDetail,
  RoutingToolSkillItem,
} from "../src/lib/routingToolSkills";
import type { DashboardFilters } from "../src/routes/observability/types";

const activityMetrics = await import(
  "../src/routes/observability/activityMetrics"
);
const routingActivitySources = await import(
  "../src/lib/routingActivitySources"
);
const reactRouterDom = await import("react-router-dom");
const utils = await import("../src/lib/utils");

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
mock.module("@/lib/routingActivitySources", () => routingActivitySources);
mock.module("@/lib/routingToolExchanges", () => ({
  getRoutingToolExchanges: () =>
    Promise.resolve({ total_items: null, items: [], next_offset: null }),
}));
mock.module("@/lib/utils", () => utils);
mock.module("@/routes/observability/activityMetrics", () => ({ ...activityMetrics }));
mock.module("@/routes/observability/ToolSkillTrendChart", () => ({
  ToolSkillTrendChart: ({
    stackSkillActivity,
  }: {
    stackSkillActivity?: boolean;
  }) => <div>{stackSkillActivity ? "Stacked Skill Activity" : "Trend"}</div>,
}));
mock.module("@/routes/observability/ToolExchangeHistory", () => ({
  ToolExchangeHistory: () => <div>Recent Exchanges</div>,
}));
mock.module("react-router-dom", () => ({
  ...reactRouterDom,
  Link: ({
    children,
    to,
    ...props
  }: {
    children: ReactNode;
    to: string;
    [key: string]: unknown;
  }) => <a href={to} {...props}>{children}</a>,
}));

const { ToolSkillDetailSheet } = await import(
  "../src/routes/observability/ToolSkillDetailSheet"
);

const item: RoutingToolSkillItem = {
  capability_id: "openai-docs",
  observed_name: "openai-docs",
  uses: 4,
  file_reads: 2,
  identity_count: 0,
  top_identity: null,
  latest_at: "2026-08-20T12:00:00Z",
};

const filters: DashboardFilters = {
  range: "1w",
  rangeStart: null,
  rangeEnd: null,
  routerId: "rtr_1",
  peopleOrKeys: [],
  models: ["openai/gpt-5.5"],
  provider: "all",
  status: "all",
  sourceProtocols: ["openai_chat", "openai_responses"],
};

const detail: RoutingToolSkillDetail = {
  from_at: "2026-08-20T00:00:00Z",
  to_at: "2026-08-21T00:00:00Z",
  bucket_seconds: 3600,
  mode: "skills",
  item,
  series: [],
  identities: [
    {
      id: "person:usr_1",
      identity_type: "person",
      name: "Ada Lovelace",
      detail: "ada@example.com",
      uses: 3,
      file_reads: 1,
      latest_at: "2026-08-20T12:00:00Z",
      api_keys: [{
        id: "oak_assigned",
        label: "Ada's Key",
        key_prefix: "dari_ada",
        uses: 3,
        file_reads: 1,
      }],
    },
    {
      id: "key:oak_1",
      identity_type: "api_key",
      name: "Shared Key",
      detail: "dari_test... · Shared / Unassigned",
      uses: 1,
      file_reads: 1,
      latest_at: "2026-08-20T12:00:00Z",
      api_keys: [],
    },
  ],
  versions: [{
    version: null,
    uses: 4,
    file_reads: 2,
    latest_at: "2026-08-20T12:00:00Z",
  }],
  sources: [
    { source: "skill_command_expansion", uses: 3, file_reads: 0 },
    { source: "skill_content_injection", uses: 1, file_reads: 0 },
    { source: "skill_file_read", uses: 0, file_reads: 2 },
  ],
  origins: [
    {
      capability_id: "unattributed:name:openai-docs",
      source_protocol: "openai_chat",
      evidence_source: "skill_command_expansion",
      uses: 2,
      file_reads: 0,
    },
    {
      capability_id: "claude:name:openai-docs",
      source_protocol: "anthropic_messages",
      evidence_source: "skill_command_expansion",
      uses: 1,
      file_reads: 0,
    },
    {
      capability_id: "codex:name:openai-docs",
      source_protocol: "openai_responses",
      evidence_source: "skill_content_injection",
      uses: 1,
      file_reads: 0,
    },
    {
      capability_id: "unattributed:name:openai-docs",
      source_protocol: "openai_chat",
      evidence_source: "skill_file_read",
      uses: 0,
      file_reads: 2,
    },
  ],
};

test("renders grouped skill origins and hides an all-unversioned section", () => {
  const markup = renderToStaticMarkup(
    <ToolSkillDetailSheet
      organizationId="org_1"
      mode="skills"
      item={item}
      detail={detail}
      totalUses={4}
      filters={filters}
      timeRange={{ startMs: 0, endMs: 1 }}
      loading={false}
      error={null}
      open
      onOpenChange={() => undefined}
      triggerRef={{ current: null }}
      refreshVersion={0}
      trackActivityRequest={(_name, _key, request) => request}
    />,
  );

  expect(markup).toContain("Skill Origins");
  expect(markup).toContain("Stacked Skill Activity");
  expect(markup).toContain("Skill Uses");
  expect(markup).toContain("Skill File Reads");
  expect(markup).not.toContain("Skill detail metric");
  expect(markup).toContain("unattributed:name:openai-docs");
  expect(markup).toContain("claude:name:openai-docs");
  expect(markup).toContain("codex:name:openai-docs");
  expect(markup).toContain("Chat Completions");
  expect(markup).toContain("Anthropic Messages");
  expect(markup).toContain("OpenAI Responses");
  expect(markup).toContain("Skill Content Injection");
  expect(markup).toContain("Skill File Read");
  expect(markup).toContain("2 File Reads");
  expect(markup).toContain("1 Use · 1 File Read");
  expect(markup).not.toContain("1 Uses");
  expect(markup).not.toContain("1 File Reads");
  expect(markup).not.toContain("Observed Versions");
  expect(markup).not.toContain("Unversioned");
  expect(markup).toContain("focus_person=usr_1");
  expect(markup).toContain("identity=person%3Ausr_1");
  expect(markup).toContain("focus_key=oak_assigned");
  expect(markup).toContain("identity=key%3Aoak_assigned");
  expect(markup).toContain("focus_key=oak_1");
});
