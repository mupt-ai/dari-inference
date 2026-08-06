import type { RoutingActivitySourceProtocol } from "@/lib/routingActivitySources";

export type DateRangePreset =
  | "15m"
  | "30m"
  | "1h"
  | "3h"
  | "1d"
  | "2d"
  | "1w"
  | "1mo"
  | "1y";

export type DashboardFilters = {
  range: DateRangePreset | "custom";
  rangeStart: string | null;
  rangeEnd: string | null;
  routerId: string;
  peopleOrKeys: string[];
  models: string[];
  provider: string;
  status: string;
  sourceProtocols: RoutingActivitySourceProtocol[];
};

export type TimeRange = {
  startMs: number;
  endMs: number;
};
