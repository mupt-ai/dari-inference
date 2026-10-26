import { useEffect, useMemo, useState } from "react";
import { BookOpen, ExternalLink, Wrench } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import { routeLabel } from "@/lib/reasoning";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import type { RoutingActivityIdentityApiKey } from "@/lib/routingPeopleActivity";
import type {
  RoutingActivitySourceProtocol,
} from "@/lib/routingActivitySources";
import {
  getRoutingToolSkillActivity,
  type RoutingToolSkillActivity,
  type RoutingToolSkillItem,
} from "@/lib/routingToolSkills";
import { cn, errorMessage } from "@/lib/utils";
import { HorizontalBars } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatPercent,
  formatSkillActivityCounts,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import type { IdentityRow } from "@/routes/observability/peopleKeysRows";
import { activityBucketSeconds } from "@/routes/observability/timeSeries";
import type { TimeRange } from "@/routes/observability/types";

export function PeopleKeysDetail({
  organizationId,
  row,
  timeRange,
  sourceProtocols,
  focusedApiKeyId,
  open,
  onOpenChange,
  onOpenConversations,
  onCloseAutoFocus,
}: {
  organizationId: string;
  row: IdentityRow | null;
  timeRange: TimeRange;
  sourceProtocols: RoutingActivitySourceProtocol[];
  focusedApiKeyId?: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenConversations: (apiKeyId: string) => void;
  onCloseAutoFocus: (event: Event) => void;
}) {
  if (!row) return null;

  const modelRows = row.modelMix.map((item) => ({
    label: routeLabel(item.model, item.thinking_level),
    value: row.modelSteps === 0 ? 0 : item.model_steps / row.modelSteps,
  }));
  const apiKeys = [...row.apiKeys].sort(
    (left, right) =>
      Number(right.id === focusedApiKeyId) -
      Number(left.id === focusedApiKeyId),
  );

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        onCloseAutoFocus={onCloseAutoFocus}
        className="w-full overflow-y-auto p-0 data-[state=closed]:duration-150 data-[state=open]:duration-150 sm:max-w-lg"
      >
        <SheetHeader className="border-b border-border px-5 py-5 pr-12 text-left">
          <SheetTitle className="text-base font-medium text-balance">
            {row.name}
          </SheetTitle>
          <SheetDescription className="text-xs text-pretty">
            {row.secondary}
          </SheetDescription>
        </SheetHeader>

        <div className="space-y-6 p-5">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-4">
            <DetailMetric
              label="Conversations"
              value={String(row.conversations)}
            />
            <DetailMetric label="Messages Sent" value={String(row.messages)} />
            <DetailMetric
              label="Tokens"
              value={formatNumber(row.tokens)}
            />
            <DetailMetric label="Spend" value={formatUsd(row.spend, true)} />
          </dl>

          <MostUsedCapabilities
            organizationId={organizationId}
            row={row}
            timeRange={timeRange}
            sourceProtocols={sourceProtocols}
            open={open}
          />

          <div className="border-t border-border pt-5">
            <div className="mb-3 text-xs font-medium">
              {row.personId ? "Assigned Keys" : "API Key"}
            </div>
            <div className="space-y-2">
              {apiKeys.map((key) => {
                const content = (
                  <>
                    <div className="min-w-0 text-left">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-xs" title={key.label}>
                          {key.label}
                        </span>
                        <ApiKeyStatus status={key.status} />
                      </div>
                      <div className="mt-1 truncate text-[10px] text-muted-foreground">
                        {key.key_prefix}…
                      </div>
                    </div>
                    <span className="flex size-8 shrink-0 items-center justify-center text-muted-foreground">
                      <ExternalLink className="size-3.5" aria-hidden="true" />
                    </span>
                  </>
                );
                return (
                  <button
                    key={key.id}
                    type="button"
                    className={cn(
                      "flex min-h-11 w-full min-w-0 items-center justify-between gap-3 border bg-muted/20 p-3 hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                      key.id === focusedApiKeyId
                        ? "border-brand/60 bg-brand/5"
                        : "border-border",
                    )}
                    onClick={() => onOpenConversations(key.id)}
                    aria-label={`View conversations for ${key.label}`}
                    title="View Conversations"
                  >
                    {content}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="border-t border-border pt-5">
            <div className="mb-3 text-xs font-medium">Model Mix</div>
            <HorizontalBars rows={modelRows} valueFormatter={formatPercent} />
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

function MostUsedCapabilities({
  organizationId,
  row,
  timeRange,
  sourceProtocols,
  open,
}: {
  organizationId: string;
  row: IdentityRow;
  timeRange: TimeRange;
  sourceProtocols: RoutingActivitySourceProtocol[];
  open: boolean;
}) {
  const [activity, setActivity] = useState<{
    tools: RoutingToolSkillActivity | null;
    skills: RoutingToolSkillActivity | null;
  }>({ tools: null, skills: null });
  const [errors, setErrors] = useState<{
    tools: string | null;
    skills: string | null;
  }>({ tools: null, skills: null });
  const [loading, setLoading] = useState(false);
  const apiKeyIds = useMemo(
    () => (row.personId ? [] : row.apiKeys.map((key) => key.id)),
    [row.apiKeys, row.personId],
  );

  useEffect(() => {
    if (!open) return;

    const controller = new AbortController();
    const filters = {
      start: new Date(timeRange.startMs),
      end: new Date(timeRange.endMs),
      bucketSeconds: activityBucketSeconds(timeRange),
      apiKeyIds,
      userIds: row.personId ? [row.personId] : [],
    };
    setActivity({ tools: null, skills: null });
    setErrors({ tools: null, skills: null });
    setLoading(true);
    void Promise.allSettled([
      getRoutingToolSkillActivity(
        organizationId,
        {
          ...filters,
          mode: "tools",
          sourceProtocols,
          seriesMetric: "uses",
        },
        controller.signal,
      ),
      getRoutingToolSkillActivity(
        organizationId,
        {
          ...filters,
          mode: "skills",
          sourceProtocols,
          seriesMetric: "activity",
        },
        controller.signal,
      ),
    ])
      .then(([tools, skills]) => {
        if (controller.signal.aborted) return;
        setActivity({
          tools: tools.status === "fulfilled" ? tools.value : null,
          skills: skills.status === "fulfilled" ? skills.value : null,
        });
        setErrors({
          tools:
            tools.status === "rejected" && !isAbort(tools.reason)
              ? errorMessage(tools.reason)
              : null,
          skills:
            skills.status === "rejected" && !isAbort(skills.reason)
              ? errorMessage(skills.reason)
              : null,
        });
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [
    apiKeyIds,
    open,
    organizationId,
    row.personId,
    sourceProtocols,
    timeRange.endMs,
    timeRange.startMs,
  ]);

  return (
    <section className="border-t border-border pt-5">
      <div className="grid gap-5 sm:grid-cols-2">
        <CapabilityList
          title="Most Used Tools"
          mode="tools"
          icon={Wrench}
          items={activity.tools?.items.slice(0, 5) ?? []}
          loading={loading}
          error={errors.tools}
          emptyLabel="No Tool Calls"
        />
        <CapabilityList
          title="Most Active Skills"
          mode="skills"
          icon={BookOpen}
          items={activity.skills?.items.slice(0, 5) ?? []}
          loading={loading}
          error={errors.skills}
          emptyLabel="No Skill Activity"
        />
      </div>
    </section>
  );
}

function CapabilityList({
  title,
  mode,
  icon: Icon,
  items,
  loading,
  error,
  emptyLabel,
}: {
  title: string;
  mode: "tools" | "skills";
  icon: typeof Wrench;
  items: RoutingToolSkillItem[];
  loading: boolean;
  error: string | null;
  emptyLabel: string;
}) {
  return (
    <div className="min-w-0">
      <h3 className="flex items-center gap-2 text-xs font-medium">
        <Icon className="size-3.5 text-muted-foreground" aria-hidden="true" />
        {title}
      </h3>
      <div className="mt-3 divide-y divide-border border-y border-border">
        {loading ? (
          Array.from({ length: 3 }, (_, index) => (
            <div
              key={index}
              className="flex items-center justify-between gap-3 py-2.5"
            >
              <Skeleton className="h-3 w-28" />
              <Skeleton className="h-3 w-6" />
            </div>
          ))
        ) : error ? (
          <p className="py-4 text-center text-[11px] text-destructive">
            {error}
          </p>
        ) : items.length ? (
          items.map((item) => (
            <div
              key={item.capability_id}
              className="flex min-w-0 items-center justify-between gap-3 py-2.5"
            >
              <span
                className="min-w-0 truncate text-[11px] text-foreground"
                title={item.observed_name}
              >
                {item.observed_name}
              </span>
              <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
                {mode === "tools"
                  ? item.uses
                  : formatSkillActivityCounts(item.uses, item.file_reads)}
              </span>
            </div>
          ))
        ) : (
          <p className="py-4 text-center text-[11px] text-muted-foreground">
            {emptyLabel}
          </p>
        )}
      </div>
    </div>
  );
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function DetailMetric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[10px] text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-base font-medium tabular-nums">{value}</dd>
    </div>
  );
}

function ApiKeyStatus({
  status,
}: {
  status: RoutingActivityIdentityApiKey["status"];
}) {
  if (status === "active") return null;
  return (
    <span
      className={cn(
        "inline-flex h-5 items-center border px-1.5 text-[10px]",
        status === "revoked"
          ? "border-red-500/25 bg-red-500/10 text-red-300"
          : "border-amber-500/25 bg-amber-500/10 text-amber-300",
      )}
    >
      {status === "revoked" ? "Revoked" : "Expired"}
    </span>
  );
}
