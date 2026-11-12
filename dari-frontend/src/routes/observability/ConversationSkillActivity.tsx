import { BookOpen, ChevronDown, FileSearch } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";

import type { RoutingConversationSkillEvent } from "@/lib/routingConversations";
import { activityFilterSearchFromParams } from "./activityFilterParams";

type SkillActivityRow = RoutingConversationSkillEvent & { count: number };

export function ConversationSkillSummary({
  events,
}: {
  events: RoutingConversationSkillEvent[] | undefined;
}) {
  const rows = groupedSkillEvents(events);
  if (rows.length === 0) return null;
  const visible = rows.slice(0, 2);
  const remaining = rows.length - visible.length;

  return (
    <span className="flex min-w-0 flex-wrap items-center gap-1.5">
      {visible.map((row) => (
        <SkillSummaryItem key={skillEventKey(row)} row={row} />
      ))}
      {remaining > 0 ? (
        <span className="text-[11px] text-muted-foreground">
          +{remaining} More
        </span>
      ) : null}
    </span>
  );
}

export function ConversationSkillActivity({
  events,
}: {
  events: RoutingConversationSkillEvent[] | undefined;
}) {
  const [searchParams] = useSearchParams();
  const filterSearch = activityFilterSearchFromParams(searchParams);
  const rows = groupedSkillEvents(events);
  if (rows.length === 0) return null;
  const eventCount = rows.reduce((total, row) => total + row.count, 0);

  return (
    <details className="group">
      <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 pr-3 text-[11px] text-muted-foreground hover:text-brand focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
        <span className="flex items-center gap-2">
          <BookOpen className="size-3.5 text-brand" aria-hidden="true" />
          <span>
            Skill Activity - <span className="tabular-nums">{eventCount}</span>{" "}
            {eventCount === 1 ? "Event" : "Events"}
          </span>
        </span>
        <ChevronDown
          className="size-3.5 transition-transform duration-150 group-open:rotate-180"
          aria-hidden="true"
        />
      </summary>
      <div className="divide-y divide-border/70 border-l-2 border-brand/50 bg-muted/10">
        {rows.map((row) => {
          const Icon = row.event_type === "skill_load" ? FileSearch : BookOpen;
          return (
            <Link
              key={skillEventKey(row)}
              to={skillDetailHref(row.observed_name, filterSearch)}
              className="group flex min-h-11 min-w-0 items-center justify-between gap-4 px-3 py-2.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <span className="flex min-w-0 items-center gap-2">
                <Icon
                  className="size-3.5 shrink-0 text-brand"
                  aria-hidden="true"
                />
                <span className="min-w-0">
                  <span className="block break-words text-xs text-foreground group-hover:text-brand">
                    {row.observed_name}
                  </span>
                  <span className="mt-0.5 block text-[11px] text-muted-foreground">
                    {skillEventLabel(row.event_type)}
                    {row.skill_version ? ` · Version ${row.skill_version}` : ""}
                  </span>
                </span>
              </span>
              {row.count > 1 ? (
                <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
                  {row.count} Events
                </span>
              ) : null}
            </Link>
          );
        })}
      </div>
    </details>
  );
}

export function skillDetailHref(
  observedName: string,
  filterSearch: string,
): string {
  const params = new URLSearchParams(filterSearch);
  params.set("focus_skill", observedName);
  return `/activity/skills?${params}`;
}

function SkillSummaryItem({ row }: { row: SkillActivityRow }) {
  const Icon = row.event_type === "skill_load" ? FileSearch : BookOpen;
  const label = skillEventLabel(row.event_type);
  return (
    <span
      className="inline-flex min-w-0 max-w-64 items-center gap-1 rounded-sm border border-border px-1 py-0.5 text-[11px] text-muted-foreground"
      title={`${label}: ${row.observed_name}`}
    >
      <Icon className="size-3 shrink-0 text-brand" aria-hidden="true" />
      <span className="truncate">
        {label}: {row.observed_name}
      </span>
      {row.count > 1 ? (
        <span className="shrink-0 tabular-nums">×{row.count}</span>
      ) : null}
    </span>
  );
}

function groupedSkillEvents(
  events: RoutingConversationSkillEvent[] | undefined,
): SkillActivityRow[] {
  const grouped = new Map<string, SkillActivityRow>();
  for (const event of events ?? []) {
    const key = skillEventKey(event);
    const current = grouped.get(key);
    if (current) {
      current.count += 1;
    } else {
      grouped.set(key, { ...event, count: 1 });
    }
  }
  return [...grouped.values()];
}

function skillEventKey(
  event: Pick<
    RoutingConversationSkillEvent,
    "event_type" | "capability_id" | "skill_version" | "evidence_source"
  >,
): string {
  return JSON.stringify([
    event.event_type,
    event.capability_id,
    event.skill_version,
    event.evidence_source,
  ]);
}

function skillEventLabel(
  eventType: RoutingConversationSkillEvent["event_type"],
): "Skill Use" | "Skill File Read" {
  return eventType === "skill_load" ? "Skill File Read" : "Skill Use";
}
