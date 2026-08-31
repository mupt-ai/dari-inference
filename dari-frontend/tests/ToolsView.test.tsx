import { expect, mock, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

const utils = await import("../src/lib/utils");

import {
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
} from "../src/routes/observability/activityFilterParams";

const begin = () => ({
  succeed: () => undefined,
  fail: () => undefined,
});

const resources = [
  {
    data: null,
    error: "Activity metrics are unavailable",
    isLoading: false,
    begin,
  },
  {
    data: {
      total_items: 1,
      items: [
        {
          capability_id: "bash",
          observed_name: "Bash",
          uses: 3,
          file_reads: 0,
          identity_count: 1,
          top_identity: null,
          latest_at: "2026-08-05T12:00:00Z",
        },
      ],
      next_offset: null,
    },
    error: null,
    isLoading: false,
    begin,
  },
  { data: null, error: null, isLoading: false, begin },
];
let resourceIndex = 0;

test("keeps the inventory visible when activity metrics fail", async () => {
  mock.module("@/components/ui/skeleton", () => ({
    Skeleton: () => <span>Loading</span>,
  }));
  mock.module("@/lib/routingToolSkills", () => ({
    getRoutingToolSkillActivity: () => Promise.reject(new Error("unused")),
    getRoutingToolSkillDetail: () => Promise.reject(new Error("unused")),
    getRoutingToolSkillInventory: () => Promise.reject(new Error("unused")),
  }));
  mock.module("@/lib/utils", () => utils);
  mock.module("@/routes/observability/activityComponents", () => ({
    ActivityErrorBanner: ({ message }: { message: string }) => (
      <div>{message}</div>
    ),
    EmptyState: ({
      title,
      description,
    }: {
      title: string;
      description: string;
    }) => (
      <div>
        {title}: {description}
      </div>
    ),
    MetricBand: () => <div>Metrics</div>,
    Panel: ({ children }: { children: ReactNode }) => <div>{children}</div>,
    SectionHeader: ({ title }: { title: string }) => <h2>{title}</h2>,
  }));
  mock.module("@/routes/observability/activityMetrics", () => ({
    formatPercent: (value: number) => String(value),
    formatSkillActivityCounts: (uses: number, fileReads: number) =>
      `${uses} Uses · ${fileReads} File Reads`,
    formatShortDate: (value: string) => value,
  }));
  mock.module("@/routes/observability/activityFilterState", () => ({
    activityFilterSearchParams,
    activityFiltersFromSearchParams,
    routingQueryFilters: () => ({}),
  }));
  mock.module("@/routes/observability/activityDataState", () => ({
    activityFilterScopeKey: () => "activity-scope",
    useScopedActivityResource: () => resources[resourceIndex++],
  }));
  mock.module("@/routes/observability/ToolSkillInventory", () => ({
    ToolSkillInventory: ({
      rows,
    }: {
      rows: Array<{ observed_name: string }>;
    }) => <div>Inventory: {rows.map((row) => row.observed_name).join(", ")}</div>,
  }));
  mock.module("@/routes/observability/ToolSkillDetailSheet", () => ({
    ToolSkillDetailSheet: () => null,
  }));
  mock.module("@/routes/observability/ToolSkillTrendChart", () => ({
    ToolSkillTrendChart: () => <div>Trend</div>,
  }));
  mock.module("@/routes/observability/SkillActivityComparisonChart", () => ({
    SkillActivityComparisonChart: () => <div>Skill Trend</div>,
  }));
  mock.module("@/routes/observability/toolSkillTrendData", () => ({
    ALL_TOOL_SKILL_SERIES_ID: "$all",
  }));
  mock.module("@/routes/observability/timeSeries", () => ({
    activityBucketSeconds: () => 60,
  }));

  const { ToolsView } = await import(
    "../src/routes/observability/ToolsView"
  );
  try {
    resourceIndex = 0;
    const markup = renderToStaticMarkup(
      <MemoryRouter>
        <ToolsView
          organizationId="org_123"
          filters={{
            range: "1w",
            rangeStart: null,
            rangeEnd: null,
            routerId: "",
            peopleOrKeys: [],
            models: [],
            provider: "",
            status: "",
            sourceProtocols: ["openai_chat"],
          }}
          timeRange={{ startMs: 0, endMs: 1 }}
          mode="tools"
          refreshVersion={0}
          trackActivityRequest={async (_name, _scope, request) => request}
        />
      </MemoryRouter>,
    );

    expect(markup).toContain("Tool Activity Could Not Be Loaded");
    expect(markup).toContain("Activity metrics are unavailable");
    expect(markup).toContain("Inventory: Bash");
  } finally {
    mock.restore();
  }
});
