import type { DashboardFilters, TimeRange } from "@/routes/observability/types";

const MINUTE_MS = 60 * 1000;
const FILTER_OPTIONS_REFRESH_INTERVAL_MS = 15 * MINUTE_MS;

const RANGE_DURATION_MS = {
  "15m": 15 * 60 * 1000,
  "30m": 30 * 60 * 1000,
  "1h": 60 * 60 * 1000,
  "3h": 3 * 60 * 60 * 1000,
  "1d": 24 * 60 * 60 * 1000,
  "2d": 2 * 24 * 60 * 60 * 1000,
  "1w": 7 * 24 * 60 * 60 * 1000,
  "1mo": 30 * 24 * 60 * 60 * 1000,
  "1y": 365 * 24 * 60 * 60 * 1000,
} as const;

export function resolveTimeRange(
  filters: Pick<DashboardFilters, "range" | "rangeStart" | "rangeEnd">,
  nowMs: number = Date.now()
): TimeRange {
  const endMs =
    filters.range === "custom" && filters.rangeEnd
      ? Date.parse(filters.rangeEnd)
      : Math.ceil(nowMs / MINUTE_MS) * MINUTE_MS;
  const calendarDayCount = calendarDaysForRange(filters.range);
  if (calendarDayCount !== null) {
    return {
      startMs: calendarRangeStart(nowMs, calendarDayCount),
      endMs,
    };
  }
  const startMs =
    filters.range === "custom" && filters.rangeStart
      ? Date.parse(filters.rangeStart)
      : endMs -
        RANGE_DURATION_MS[filters.range === "custom" ? "1w" : filters.range];

  return { startMs, endMs };
}

function calendarRangeStart(endMs: number, dayCount: number): number {
  const start = new Date(endMs);
  start.setHours(0, 0, 0, 0);
  start.setDate(start.getDate() - (dayCount - 1));
  return start.getTime();
}

function calendarDaysForRange(
  range: DashboardFilters["range"]
): number | null {
  switch (range) {
    case "1w":
      return 7;
    case "1mo":
      return 30;
    case "1y":
      return 365;
    default:
      return null;
  }
}

export function activityRefreshIntervalMs(
  range: DashboardFilters["range"],
): number | null {
  return range === "custom" || range === "1mo" || range === "1y"
    ? null
    : MINUTE_MS;
}

export function activityFilterOptionsNowMs(nowMs: number): number {
  return (
    Math.floor(nowMs / FILTER_OPTIONS_REFRESH_INTERVAL_MS) *
    FILTER_OPTIONS_REFRESH_INTERVAL_MS
  );
}

export const sum = (values: number[]): number =>
  values.reduce((total, value) => total + value, 0);

export const unique = <T,>(values: T[]): T[] => Array.from(new Set(values));

export function formatUsd(value: number, compact = false): string {
  const magnitude = Math.abs(value);
  if (compact && magnitude < 0.01) {
    return `${value < 0 ? "-" : ""}$${magnitude.toFixed(4)}`;
  }
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: magnitude < 1 ? 3 : 2,
    maximumFractionDigits: magnitude < 1 ? 3 : 2,
  }).format(value);
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("en-US", {
    notation: value >= 10_000 ? "compact" : "standard",
    maximumFractionDigits: 1,
  }).format(value);
}

export function formatPercent(value: number): string {
  return new Intl.NumberFormat("en-US", {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(value);
}

export function formatSkillActivityCounts(
  uses: number,
  fileReads: number,
  omitZero = false,
): string {
  const counts = [
    { value: uses, label: `${uses} ${uses === 1 ? "Use" : "Uses"}` },
    {
      value: fileReads,
      label: `${fileReads} ${fileReads === 1 ? "File Read" : "File Reads"}`,
    },
  ];
  const visibleCounts = omitZero
    ? counts.filter(({ value }) => value > 0)
    : counts;
  return (visibleCounts.length > 0 ? visibleCounts : counts)
    .map(({ label }) => label)
    .join(" · ");
}

// Effective share of the most-expensive-model counterfactual that routing
// saved: savings ÷ (observed spend + savings). The denominator reconstructs
// the counterfactual total because persisted savings are exactly
// counterfactual − observed over the same priced requests.
export function savingsRate(
  spendUsd: number,
  savingsUsd: number | null,
): number | null {
  if (savingsUsd === null) return null;
  const counterfactual = spendUsd + savingsUsd;
  if (counterfactual <= 0) return null;
  return savingsUsd / counterfactual;
}

export function formatShortDate(value: string): string {
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(value));
}

export function formatProviderName(provider: string | null): string {
  if (!provider) return "No Provider";
  const knownNames: Record<string, string> = {
    anthropic: "Anthropic",
    fireworks: "Fireworks",
    openai: "OpenAI",
  };
  return (
    knownNames[provider] ??
    provider
      .split(/[-_\s]+/)
      .filter(Boolean)
      .map((part) => part[0].toUpperCase() + part.slice(1))
      .join(" ")
  );
}
