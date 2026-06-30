import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/admin/AdminFeedback";
import { ActiveBadge, DeletedBadge } from "@/components/admin/OrganizationStatusBadges";
import type { AdminOrganizationSummary } from "@/lib/admin";
import { formatUsd } from "@/lib/utils";

export function OrganizationSearchResults({
  searching,
  hasSearched,
  results,
  currentOrgId,
  switchingOrgId,
  onSelect,
  onSwitch,
}: {
  searching: boolean;
  hasSearched: boolean;
  results: AdminOrganizationSummary[];
  currentOrgId: string;
  switchingOrgId: string | null;
  onSelect: (org: AdminOrganizationSummary) => void;
  onSwitch: (org: AdminOrganizationSummary) => Promise<void>;
}) {
  if (searching) {
    return (
      <div className="space-y-2">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </div>
    );
  }
  if (results.length === 0) {
    return (
      <EmptyState>
        {hasSearched ? "No Matching Organizations." : "Searching…"}
      </EmptyState>
    );
  }
  return (
    <div className="overflow-hidden border border-border">
      <ul className="divide-y divide-border">
        {results.map((org) => {
          const isCurrent = currentOrgId === org.id;
          const isDeleted = Boolean(org.deleted_at);
          const isSwitching = switchingOrgId === org.id;
          return (
            <li
              key={org.id}
              className="flex items-center gap-4 pr-4 transition-colors hover:bg-muted/40"
            >
              <button
                type="button"
                onClick={() => onSelect(org)}
                className="flex flex-1 items-center gap-6 px-4 py-3 text-left"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-medium">{org.name}</span>
                    {isDeleted ? <DeletedBadge /> : null}
                    {isCurrent ? <ActiveBadge /> : null}
                  </div>
                  <div className="mt-0.5 truncate text-xs text-muted-foreground">
                    <span className="font-mono">{org.slug}</span>
                    <span className="px-1.5">·</span>
                    {org.created_by_email}
                  </div>
                </div>
                <div className="hidden shrink-0 items-center gap-6 sm:flex">
                  <ResultMetric label="Agents" value={formatCount(org.agent_count)} />
                  <ResultMetric
                    label="Sessions"
                    value={formatCount(org.session_count)}
                  />
                  <ResultMetric
                    label="Credits"
                    value={formatUsd(org.credit_remaining_usd)}
                  />
                </div>
              </button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void onSwitch(org)}
                disabled={isCurrent || isDeleted || isSwitching}
                className="shrink-0"
              >
                {isCurrent
                  ? "Current"
                  : isSwitching
                    ? "Switching…"
                    : "Switch"}
              </Button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function ResultMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="w-20 text-right">
      <div className="text-sm tabular-nums text-foreground">{value}</div>
      <div className="text-[10px] uppercase tracking-widest text-muted-foreground">
        {label}
      </div>
    </div>
  );
}

function formatCount(value: number): string {
  return value.toLocaleString();
}
