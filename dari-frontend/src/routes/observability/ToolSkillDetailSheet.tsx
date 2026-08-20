import type { RefObject } from "react";
import { BookOpen, KeyRound, UserRound, Wrench } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { activitySourceProtocolLabel } from "@/lib/routingActivitySources";
import type {
  RoutingToolSkillDetail,
  RoutingToolSkillItem,
  RoutingToolSkillMode,
  RoutingToolSkillEvidenceSource,
} from "@/lib/routingToolSkills";
import { cn } from "@/lib/utils";
import {
  formatPercent,
  formatShortDate,
} from "@/routes/observability/activityMetrics";
import { ToolSkillTrendChart } from "@/routes/observability/ToolSkillTrendChart";
import type { TimeRange } from "@/routes/observability/types";

export function ToolSkillDetailSheet({
  mode,
  item,
  detail,
  totalUses,
  timeRange,
  loading,
  error,
  open,
  onOpenChange,
  triggerRef,
}: {
  mode: RoutingToolSkillMode;
  item: RoutingToolSkillItem | null;
  detail: RoutingToolSkillDetail | null;
  totalUses: number;
  timeRange: TimeRange;
  loading: boolean;
  error: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  triggerRef: RefObject<HTMLButtonElement | null>;
}) {
  if (!item) return null;
  const isTools = mode === "tools";
  const hasObservedVersions = detail?.versions.some(
    (version) => version.version !== null,
  ) ?? false;
  const Icon = isTools ? Wrench : BookOpen;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          triggerRef.current?.focus();
        }}
        className="w-full overflow-y-auto p-0 data-[state=closed]:duration-150 data-[state=open]:duration-150 sm:max-w-2xl"
      >
        <SheetHeader className="border-b border-border px-5 py-5 pr-12 text-left">
          <div className="flex min-w-0 items-start gap-3">
            <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center border border-border bg-muted/30 text-muted-foreground">
              <Icon className="size-4" aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <SheetTitle
                className={cn(
                  "truncate text-base font-medium",
                  isTools && "font-mono text-sm"
                )}
              >
                {item.observed_name}
              </SheetTitle>
              <SheetDescription className="mt-1 text-xs text-pretty">
                {isTools
                  ? "Model-emitted tool usage by assigned person and shared API key."
                  : "Explicitly observed skill use by assigned person and shared API key."}
              </SheetDescription>
            </div>
          </div>
        </SheetHeader>

        <div className="space-y-6 p-5">
          <section>
            <h3 className="text-xs font-medium">
              {isTools ? "Tool Calls" : "Skill Uses"} Over Time
            </h3>
            <div className="mt-3 border-y border-border py-3">
              <ToolSkillTrendChart
                mode={mode}
                points={detail?.series ?? []}
                items={[detail?.item ?? item]}
                selectedIds={[item.capability_id]}
                timeRange={timeRange}
                loading={loading}
                compact
              />
            </div>
          </section>

          <dl className="grid grid-cols-2 gap-x-4 gap-y-4 sm:grid-cols-4">
            <DetailMetric
              label={isTools ? "Calls" : "Uses"}
              value={String(detail?.item.uses ?? item.uses)}
            />
            <DetailMetric
              label="People & Keys"
              value={String(detail?.identities.length ?? item.identity_count)}
            />
            <DetailMetric
              label="Usage Share"
              value={formatPercent(totalUses ? item.uses / totalUses : 0)}
            />
            <DetailMetric label="Latest" value={formatShortDate(item.latest_at)} />
          </dl>

          {error ? (
            <div className="border border-destructive/30 bg-destructive/5 p-3 text-xs text-destructive">
              {error}
            </div>
          ) : null}

          <section className="border-t border-border pt-5">
            <h3 className="text-xs font-medium">Usage By Person & Key</h3>
            <div className="mt-3 divide-y divide-border border-y border-border">
              {loading ? (
                Array.from({ length: 3 }, (_, index) => (
                  <div key={index} className="py-3">
                    <Skeleton className="h-12 w-full" />
                  </div>
                ))
              ) : detail?.identities.length ? (
                detail.identities.map((identity) => {
                  const assignedPerson = identity.identity_type === "person";
                  const IdentityIcon = assignedPerson ? UserRound : KeyRound;
                  return (
                    <div key={identity.id} className="py-3">
                      <div className="flex min-w-0 items-start gap-3">
                        <span className="flex size-7 shrink-0 items-center justify-center border border-border bg-muted/30 text-muted-foreground">
                          <IdentityIcon className="size-3.5" aria-hidden="true" />
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex min-w-0 items-center justify-between gap-4">
                            <span
                              className="truncate text-xs text-foreground"
                              title={identity.name}
                            >
                              {identity.name}
                            </span>
                            <span className="shrink-0 text-xs tabular-nums text-foreground">
                              {identity.uses}
                            </span>
                          </div>
                          <div className="mt-0.5 flex min-w-0 items-center justify-between gap-4 text-[10px] text-muted-foreground">
                            <span className="truncate">{identity.detail}</span>
                            <span className="shrink-0">
                              {formatShortDate(identity.latest_at)}
                            </span>
                          </div>
                          {assignedPerson && identity.api_keys.length ? (
                            <div className="mt-3 space-y-1.5">
                              {identity.api_keys.map((key) => (
                                <div
                                  key={key.id}
                                  className="flex min-w-0 items-center justify-between gap-3 text-[10px]"
                                >
                                  <span className="min-w-0 truncate text-muted-foreground">
                                    {key.label} · {key.key_prefix}...
                                  </span>
                                  <span className="shrink-0 tabular-nums text-foreground">
                                    {key.uses}
                                  </span>
                                </div>
                              ))}
                            </div>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  );
                })
              ) : (
                <p className="py-8 text-center text-xs text-muted-foreground">
                  No attributed usage in this date range.
                </p>
              )}
            </div>
          </section>

          {!isTools && detail ? (
            <div className="grid gap-6 border-t border-border pt-5 sm:grid-cols-2">
              {hasObservedVersions ? (
                <section>
                  <h3 className="text-xs font-medium">Observed Versions</h3>
                  <div className="mt-3 divide-y divide-border border-y border-border text-xs">
                    {detail.versions.map((version) => (
                      <div
                        key={version.version ?? "unversioned"}
                        className="flex items-center justify-between gap-4 py-2.5"
                      >
                        <span className="min-w-0 truncate font-mono text-[11px] text-foreground">
                          {version.version ?? "Unversioned"}
                        </span>
                        <span className="shrink-0 tabular-nums text-muted-foreground">
                          {version.uses}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              ) : null}

              <section>
                <h3 className="text-xs font-medium">Evidence Sources</h3>
                <div className="mt-3 divide-y divide-border border-y border-border text-xs">
                  {detail.sources.map((source) => (
                    <div
                      key={source.source}
                      className="flex items-center justify-between gap-4 py-2.5"
                    >
                      <span className="text-muted-foreground">
                        {sourceLabel(source.source)}
                      </span>
                      <span className="tabular-nums text-foreground">
                        {source.uses}
                      </span>
                    </div>
                  ))}
                </div>
              </section>

              <section className={cn(hasObservedVersions && "sm:col-span-2")}>
                <h3 className="text-xs font-medium">Skill Origins</h3>
                <div className="mt-3 divide-y divide-border border-y border-border text-xs">
                  {detail.origins.map((origin) => (
                    <div
                      key={`${origin.capability_id}:${origin.source_protocol}:${origin.evidence_source}`}
                      className="flex min-w-0 items-center justify-between gap-4 py-2.5"
                    >
                      <div className="min-w-0">
                        <div
                          className="truncate font-mono text-[11px] text-foreground"
                          title={origin.capability_id}
                        >
                          {origin.capability_id}
                        </div>
                        <div className="mt-0.5 truncate text-[10px] text-muted-foreground">
                          {activitySourceProtocolLabel(origin.source_protocol)} ·{" "}
                          {sourceLabel(origin.evidence_source)}
                        </div>
                      </div>
                      <span className="shrink-0 tabular-nums text-foreground">
                        {origin.uses}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  );
}

function DetailMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="truncate text-[10px] text-muted-foreground">{label}</dt>
      <dd className="mt-1 truncate text-base font-medium tabular-nums" title={value}>
        {value}
      </dd>
    </div>
  );
}

function sourceLabel(source: RoutingToolSkillEvidenceSource): string {
  const labels: Record<RoutingToolSkillEvidenceSource, string> = {
    model_tool_call: "Model Tool Call",
    skill_content_injection: "Skill Content Injection",
    skill_command_expansion: "Skill Command Expansion",
    skill_tool_activation: "Skill Tool Activation",
  };
  return labels[source];
}
