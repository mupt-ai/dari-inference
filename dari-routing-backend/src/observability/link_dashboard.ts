/**
 * The "Dari Link" PostHog dashboard, as code: consumer stats (the approval
 * funnel, plans connected, connections made and ended) and developer stats
 * (apps, requests and spend by app, errors, console use). Running it again
 * updates the tiles it made, by name, and adds any new ones; tiles added by
 * hand are left alone.
 *
 *   POSTHOG_PERSONAL_API_KEY=phx_... bun run posthog:link-dashboard
 *
 * The key needs dashboard and insight write scope. POSTHOG_PROJECT_ID picks
 * the project (default: the key's current one); POSTHOG_APP_HOST the PostHog
 * instance (default https://us.posthog.com).
 *
 * Events: `link.*` from the gateway's Link pages and grants (LinkEvent) and
 * from the API's console routes; `router.request_*` with `link_app_id` for
 * requests a Link token made; `$pageview` with `surface: console`.
 */

const DASHBOARD_NAME = "Dari Link";
const DASHBOARD_DESCRIPTION =
  "Consumer and developer stats for Dari Link. Managed by dari-routing-backend/src/observability/link_dashboard.ts: edit there, not here.";

type Property = { key: string; value?: string | string[] | boolean; operator: string; type: "event" };
type Series = {
  kind: "EventsNode";
  event: string;
  custom_name?: string;
  math?: string;
  math_hogql?: string;
  math_property?: string;
  properties?: Property[];
};
type Insight = { name: string; description: string; query: Record<string, unknown> };

const LINK_REQUEST: Property = { key: "link_app_id", operator: "is_set", type: "event" };
const NOT_ENDPOINT: Property = { key: "endpoint", value: ["false"], operator: "exact", type: "event" };
const LAST_30_DAYS = { date_from: "-30d" };
const LAST_90_DAYS = { date_from: "-90d" };
// A plan's kind, or "API Key: <provider>" for a key.
const PLAN_BREAKDOWN = "if(properties.plan = 'api_key', concat('API Key: ', toString(properties.key_provider)), toString(properties.plan))";

function event(name: string, rest: Omit<Series, "kind" | "event"> = {}): Series {
  return { kind: "EventsNode", event: name, ...rest };
}

function trend(args: {
  series: Series[];
  interval?: "day" | "week";
  display?: string;
  breakdown?: { breakdown: string; breakdown_type: "event" | "hogql" };
  dateRange?: Record<string, string>;
}): Record<string, unknown> {
  return {
    kind: "InsightVizNode",
    source: {
      kind: "TrendsQuery",
      series: args.series,
      interval: args.interval ?? "day",
      dateRange: args.dateRange ?? LAST_30_DAYS,
      trendsFilter: { display: args.display ?? "ActionsLineGraph" },
      ...(args.breakdown === undefined ? {} : { breakdownFilter: args.breakdown }),
    },
  };
}

// Steps counted per opening of the approval page, which outlives a sign-in.
function funnel(series: Series[], breakdown?: string): Record<string, unknown> {
  return {
    kind: "InsightVizNode",
    source: {
      kind: "FunnelsQuery",
      series,
      dateRange: LAST_30_DAYS,
      funnelsFilter: {
        funnelVizType: "steps",
        funnelWindowInterval: 1,
        funnelWindowIntervalUnit: "day",
        funnelAggregateByHogQL: "properties.link_session_id",
      },
      ...(breakdown === undefined ? {} : { breakdownFilter: { breakdown, breakdown_type: "event" } }),
    },
  };
}

function table(sql: string): Record<string, unknown> {
  return { kind: "DataTableNode", source: { kind: "HogQLQuery", query: sql } };
}

const SESSIONS = "count(distinct properties.link_session_id)";

export const LINK_INSIGHTS: Insight[] = [
  // Consumers.
  {
    name: "Link: Opens",
    description: "Openings of the approval page a day, each counted once however many steps it took.",
    query: trend({ series: [event("link.page_viewed", { custom_name: "Link Opens", math: "hogql", math_hogql: SESSIONS })] }),
  },
  {
    name: "Link: Conversion",
    description: "Openings of the approval page that ended in an approval.",
    query: funnel([event("link.page_viewed", { custom_name: "Opened" }), event("link.approved", { custom_name: "Approved" })]),
  },
  {
    name: "Link: Conversion By App",
    description: "Opened to approved, by the app that opened Link.",
    query: funnel(
      [event("link.page_viewed", { custom_name: "Opened" }), event("link.approved", { custom_name: "Approved" })],
      "app_name",
    ),
  },
  {
    name: "Link: New User Funnel",
    description: "From the intro page while signed out, through sign-in and a first plan, to approval.",
    query: funnel([
      event("link.page_viewed", {
        custom_name: "Intro",
        properties: [{ key: "signed_in", value: ["false"], operator: "exact", type: "event" }],
      }),
      event("link.sign_in_started", { custom_name: "Sign-In Started" }),
      event("link.signed_in", { custom_name: "Signed In" }),
      event("link.plan_connected", { custom_name: "Plan Connected" }),
      event("link.approved", { custom_name: "Approved" }),
    ]),
  },
  {
    name: "Link: Approvals And Denials",
    description: "Approvals and denials a day.",
    query: trend({ series: [event("link.approved", { custom_name: "Approved" }), event("link.denied", { custom_name: "Denied" })] }),
  },
  {
    name: "Link: Sign-In Method",
    description: "How users signed in to Link: their Dari login or a texted code.",
    query: trend({
      series: [event("link.signed_in", { custom_name: "Sign-Ins" })],
      display: "ActionsPie",
      breakdown: { breakdown: "method", breakdown_type: "event" },
    }),
  },
  {
    name: "Link: Plans Connected",
    description: "Plans and API keys users connected in Link, by kind.",
    query: trend({
      series: [event("link.plan_connected", { custom_name: "Connected" })],
      interval: "week",
      display: "ActionsBar",
      breakdown: { breakdown: PLAN_BREAKDOWN, breakdown_type: "hogql" },
      dateRange: LAST_90_DAYS,
    }),
  },
  {
    name: "Link: Plan Connect Success",
    description: "Plan and key connections begun that finished, by kind.",
    query: {
      kind: "InsightVizNode",
      source: {
        kind: "FunnelsQuery",
        series: [event("link.plan_connect_started", { custom_name: "Started" }), event("link.plan_connected", { custom_name: "Connected" })],
        dateRange: LAST_30_DAYS,
        // Per user: plans are connected signed in.
        funnelsFilter: { funnelVizType: "steps", funnelWindowInterval: 1, funnelWindowIntervalUnit: "hour" },
        breakdownFilter: { breakdown: "plan", breakdown_type: "event" },
      },
    },
  },
  {
    name: "Link: Plan Connect Failures",
    description: "Plan and key connections refused, by kind and reason.",
    query: trend({
      series: [event("link.plan_connect_failed", { custom_name: "Failed" })],
      display: "ActionsTable",
      breakdown: { breakdown: "concat(" + PLAN_BREAKDOWN + ", ' / ', toString(properties.reason))", breakdown_type: "hogql" },
    }),
  },
  {
    name: "Link: Connections Made And Ended",
    description: "App connections made live (the app exchanged its code) and ended, a week. Personal endpoints left out.",
    query: trend({
      series: [
        event("link.connected", { custom_name: "Connected", properties: [NOT_ENDPOINT] }),
        event("link.disconnected", { custom_name: "Disconnected", properties: [NOT_ENDPOINT] }),
      ],
      interval: "week",
      display: "ActionsBar",
      dateRange: LAST_90_DAYS,
    }),
  },
  {
    name: "Link: Who Ended Connections",
    description: "Connections ended by the user, by the app, or for a leaked refresh token.",
    query: trend({
      series: [event("link.disconnected", { custom_name: "Disconnected", properties: [NOT_ENDPOINT] })],
      display: "ActionsPie",
      breakdown: { breakdown: "by", breakdown_type: "event" },
      dateRange: LAST_90_DAYS,
    }),
  },
  {
    name: "Link: Active Users",
    description: "Users with a request through a Link connection, and connections in use, a week.",
    query: trend({
      series: [
        event("router.request_completed", { custom_name: "Active Users", math: "dau", properties: [LINK_REQUEST] }),
        event("router.request_completed", {
          custom_name: "Active Connections",
          math: "hogql",
          math_hogql: "count(distinct properties.link_grant_id)",
          properties: [LINK_REQUEST],
        }),
      ],
      interval: "week",
      dateRange: LAST_90_DAYS,
    }),
  },
  {
    name: "Link: Personal Endpoints",
    description: "Personal endpoints users made a week.",
    query: trend({ series: [event("link.endpoint_created", { custom_name: "Endpoints" })], interval: "week", dateRange: LAST_90_DAYS }),
  },
  // Developers.
  {
    name: "Link: Apps Registered",
    description: "Apps registered a week: from the console, with an API key, or by open registration.",
    query: trend({
      series: [event("link.app_registered", { custom_name: "Apps" })],
      interval: "week",
      display: "ActionsBar",
      breakdown: { breakdown: "via", breakdown_type: "event" },
      dateRange: LAST_90_DAYS,
    }),
  },
  {
    name: "Link: Top Apps",
    description: "Each app's connections, requests, tokens, and spend through Link in the last 30 days.",
    query: table(`
SELECT
  coalesce(nullIf(names.app_name, ''), requests.app_id) AS app,
  count(DISTINCT requests.grant_id) AS active_connections,
  count() AS requests,
  countIf(requests.failed) AS failed,
  sum(requests.tokens) AS tokens,
  round(sum(requests.cost), 2) AS cost_usd
FROM (
  SELECT
    toString(properties.link_app_id) AS app_id,
    toString(properties.link_grant_id) AS grant_id,
    event = 'router.request_failed' AS failed,
    coalesce(toFloat(properties.total_tokens), 0) AS tokens,
    coalesce(toFloat(properties.total_cost_usd), 0) AS cost
  FROM events
  WHERE event IN ('router.request_completed', 'router.request_failed')
    AND isNotNull(properties.link_app_id)
    AND timestamp > now() - INTERVAL 30 DAY
) AS requests
LEFT JOIN (
  SELECT toString(properties.link_app_id) AS app_id, argMax(toString(properties.app_name), timestamp) AS app_name
  FROM events
  WHERE event IN ('link.app_registered', 'link.connected') AND isNotNull(properties.app_name)
  GROUP BY app_id
) AS names ON requests.app_id = names.app_id
GROUP BY app
ORDER BY requests DESC
LIMIT 50`),
  },
  {
    name: "Link: Connections By App",
    description: "App connections made live in the last 30 days, by app.",
    query: trend({
      series: [event("link.connected", { custom_name: "Connections", properties: [NOT_ENDPOINT] })],
      display: "ActionsBarValue",
      breakdown: { breakdown: "app_name", breakdown_type: "event" },
    }),
  },
  {
    name: "Link: Requests",
    description: "Requests Link tokens made a day, completed and failed.",
    query: trend({
      series: [
        event("router.request_completed", { custom_name: "Completed", properties: [LINK_REQUEST] }),
        event("router.request_failed", { custom_name: "Failed", properties: [LINK_REQUEST] }),
      ],
    }),
  },
  {
    name: "Link: Tokens",
    description: "Tokens through Link a day.",
    query: trend({
      series: [event("router.request_completed", { custom_name: "Tokens", math: "sum", math_property: "total_tokens", properties: [LINK_REQUEST] })],
    }),
  },
  {
    name: "Link: Spend",
    description: "What Link requests cost a day, at API prices.",
    query: trend({
      series: [event("router.request_completed", { custom_name: "USD", math: "sum", math_property: "total_cost_usd", properties: [LINK_REQUEST] })],
    }),
  },
  {
    name: "Link: Request Errors",
    description: "Link requests that failed, by error code.",
    query: trend({
      series: [event("router.request_failed", { custom_name: "Failed", properties: [LINK_REQUEST] })],
      display: "ActionsTable",
      breakdown: { breakdown: "error_code", breakdown_type: "event" },
    }),
  },
  {
    name: "Link: Console Developers",
    description: "Developers who used the console, a week. Their session replays: filter Replay by the surface = console property.",
    query: trend({
      series: [event("$pageview", {
        custom_name: "Developers",
        math: "dau",
        properties: [{ key: "surface", value: ["console"], operator: "exact", type: "event" }],
      })],
      interval: "week",
      dateRange: LAST_90_DAYS,
    }),
  },
  {
    name: "Link: Billing Checkouts",
    description: "Organizations that started Link billing checkout, a week.",
    query: trend({
      series: [event("link.billing_checkout_started", { custom_name: "Checkouts" })],
      interval: "week",
      display: "ActionsBar",
      dateRange: LAST_90_DAYS,
    }),
  },
];

type Tile = { insight: { id: number; name: string | null; deleted?: boolean } | null };

async function syncDashboard(env: Record<string, string | undefined>): Promise<string> {
  const key = env.POSTHOG_PERSONAL_API_KEY?.trim();
  if (!key) throw new Error("Set POSTHOG_PERSONAL_API_KEY to a PostHog personal API key with dashboard and insight write scope.");
  const host = (env.POSTHOG_APP_HOST?.trim() || "https://us.posthog.com").replace(/\/+$/, "");
  let project = env.POSTHOG_PROJECT_ID?.trim() || "@current";
  const api = async <T>(method: string, path: string, body?: unknown): Promise<T> => {
    const response = await fetch(`${host}/api/projects/${project}/${path}`, {
      method,
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    if (!response.ok) throw new Error(`PostHog ${method} ${path}: ${response.status} ${await response.text()}`);
    return (await response.json()) as T;
  };
  project = String((await api<{ id: number }>("GET", "")).id);

  const found = await api<{ results: Array<{ id: number; name: string; deleted?: boolean }> }>(
    "GET",
    `dashboards/?search=${encodeURIComponent(DASHBOARD_NAME)}&limit=100`,
  );
  const existing = found.results.find((dashboard) => dashboard.name === DASHBOARD_NAME && !dashboard.deleted);
  const dashboardId = existing?.id
    ?? (await api<{ id: number }>("POST", "dashboards/", { name: DASHBOARD_NAME, description: DASHBOARD_DESCRIPTION })).id;
  const { tiles } = await api<{ tiles: Tile[] }>("GET", `dashboards/${dashboardId}/`);
  const byName = new Map(
    tiles.flatMap((tile) => (tile.insight?.name && !tile.insight.deleted ? [[tile.insight.name, tile.insight.id] as const] : [])),
  );

  for (const insight of LINK_INSIGHTS) {
    const id = byName.get(insight.name);
    if (id === undefined) {
      await api("POST", "insights/", { ...insight, dashboards: [dashboardId] });
      console.log(`added ${insight.name}`);
    } else {
      await api("PATCH", `insights/${id}/`, insight);
      console.log(`updated ${insight.name}`);
    }
  }
  return `${host}/project/${project}/dashboard/${dashboardId}`;
}

if (import.meta.main) {
  console.log(await syncDashboard(process.env));
}
