import type { ReactNode } from "react";
import {
  ArrowRightLeft,
  Bot,
  Plus,
  Route as RouteIcon,
  Sliders,
  Users,
  X,
} from "lucide-react";

import { ActiveBadge, DeletedBadge } from "@/components/admin/OrganizationStatusBadges";
import { Button } from "@/components/ui/button";
import type {
  AdminOrganizationDetail,
  AdminOrganizationSummary,
  AdminRouterSummary,
} from "@/lib/admin";
import { formatUsd } from "@/lib/utils";

export function OrganizationDetail({
  detail,
  currentOrgId,
  switchingOrgId,
  onBack,
  onGrant,
  onUpdateLimit,
  onSwitch,
  updatingRouterId,
  onUpdateRouterRetention,
}: {
  detail: AdminOrganizationDetail;
  currentOrgId: string;
  switchingOrgId: string | null;
  onBack: () => void;
  onGrant: () => void;
  onUpdateLimit: () => void;
  onSwitch: (org: AdminOrganizationSummary) => Promise<void>;
  updatingRouterId: string | null;
  onUpdateRouterRetention: (
    router: AdminRouterSummary,
    zdr: boolean,
  ) => Promise<void>;
}) {
  const org = detail.organization;
  const isCurrent = currentOrgId === org.id;
  const isDeleted = Boolean(org.deleted_at);
  const isSwitching = switchingOrgId === org.id;
  return (
    <div className="flex flex-col gap-6 border-t border-border pt-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-xl font-medium tracking-tight">
              {org.name}
            </h2>
            {isDeleted ? <DeletedBadge /> : null}
            {isCurrent ? <ActiveBadge /> : null}
          </div>
          <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[max-content_1fr]">
            <DetailRow label="Slug" value={<code>{org.slug}</code>} />
            <DetailRow label="ID" value={<code>{org.id}</code>} />
            <DetailRow label="Created By" value={org.created_by_email} />
          </dl>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => void onSwitch(org)}
            disabled={isCurrent || isDeleted || isSwitching}
            className="gap-2"
          >
            <ArrowRightLeft className="h-4 w-4" />
            {isCurrent
              ? "Current"
              : isSwitching
                ? "Switching…"
                : "Switch To Org"}
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={onUpdateLimit}
            className="gap-2"
          >
            <Sliders className="h-4 w-4" />
            Update Limit
          </Button>
          <Button type="button" onClick={onGrant} className="gap-2">
            <Plus className="h-4 w-4" />
            Grant Credits
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onBack}
            aria-label="Close Organization Detail"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-px overflow-hidden border border-border bg-border sm:grid-cols-4 lg:grid-cols-7">
        <Stat
          label="Credits Remaining"
          value={formatUsd(org.credit_remaining_usd)}
          emphasized
        />
        <Stat label="Spent" value={formatUsd(org.credit_used_usd)} />
        <Stat
          label="Concurrency"
          value={formatCount(org.outstanding_message_limit)}
        />
        <Stat label="Users" value={formatCount(detail.users.length)} />
        <Stat label="Agents" value={formatCount(org.agent_count)} />
        <Stat label="Routers" value={formatCount(detail.routers.length)} />
        <Stat label="Sessions" value={formatCount(org.session_count)} />
      </div>

      <div className="space-y-6">
        <section className="border border-border p-4">
          <div className="mb-2 flex items-center gap-2">
            <Users className="h-4 w-4 text-muted-foreground" />
            <h3 className="flex-1 text-sm font-medium">Users</h3>
            <span className="text-xs tabular-nums text-muted-foreground">
              {detail.users.length}
            </span>
          </div>
          <DataTable
            empty="No Users In This Organization."
            headers={[
              { key: "user", label: "User" },
              { key: "sessions", label: "Sessions", align: "right" },
              { key: "spend", label: "Spend", align: "right" },
            ]}
            rows={detail.users.map((user) => ({
              key: user.user_id,
              cells: {
                user: (
                  <div className="min-w-0">
                    <div className="truncate">
                      {user.display_name ?? user.email}
                    </div>
                    {user.display_name ? (
                      <div className="truncate text-xs text-muted-foreground">
                        {user.email}
                      </div>
                    ) : null}
                  </div>
                ),
                sessions: (
                  <span className="tabular-nums">
                    {formatCount(user.session_count)}
                  </span>
                ),
                spend: (
                  <span className="tabular-nums">
                    {formatUsd(user.total_cost_usd)}
                  </span>
                ),
              },
            }))}
          />
        </section>

        <section className="border border-border p-4">
          <div className="mb-2 flex items-center gap-2">
            <Bot className="h-4 w-4 text-muted-foreground" />
            <h3 className="flex-1 text-sm font-medium">Agents</h3>
            <span className="text-xs tabular-nums text-muted-foreground">
              {detail.agents.length}
            </span>
          </div>
          <DataTable
            empty="No Agents Yet."
            headers={[
              { key: "agent", label: "Agent" },
              { key: "sessions", label: "Sessions", align: "right" },
              { key: "spend", label: "Spend", align: "right" },
            ]}
            rows={detail.agents.map((agent) => ({
              key: agent.id,
              cells: {
                agent: (
                  <div className="min-w-0">
                    <div className="truncate">{agent.name}</div>
                    <div className="truncate font-mono text-xs text-muted-foreground">
                      {agent.id}
                    </div>
                  </div>
                ),
                sessions: (
                  <span className="tabular-nums">
                    {formatCount(agent.session_count)}
                  </span>
                ),
                spend: (
                  <span className="tabular-nums">
                    {formatUsd(agent.total_cost_usd)}
                  </span>
                ),
              },
            }))}
          />
        </section>

        <section className="border border-border p-4">
          <div className="mb-2 flex items-center gap-2">
            <RouteIcon className="h-4 w-4 text-muted-foreground" />
            <h3 className="flex-1 text-sm font-medium">Routers</h3>
            <span className="text-xs tabular-nums text-muted-foreground">
              {detail.routers.length}
            </span>
          </div>
          <DataTable
            empty="No Routers Yet."
            headers={[
              { key: "router", label: "Router" },
              { key: "models", label: "Models", align: "right" },
              { key: "mode", label: "Mode", align: "right" },
              { key: "retention", label: "Retention", align: "right" },
            ]}
            rows={detail.routers.map((router) => ({
              key: router.id,
              cells: {
                router: (
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate">{router.name}</span>
                      {router.deleted_at ? <DeletedBadge /> : null}
                    </div>
                    <div className="truncate font-mono text-xs text-muted-foreground">
                      {router.id}
                    </div>
                    <div className="mt-1 truncate text-xs text-muted-foreground">
                      {router.enabled_models.length > 0
                        ? router.enabled_models.join(", ")
                        : "No Models"}
                    </div>
                  </div>
                ),
                models: (
                  <span className="tabular-nums">
                    {formatCount(router.enabled_models.length)}
                  </span>
                ),
                mode: (
                  <div className="text-right text-xs text-muted-foreground">
                    <div className="uppercase tracking-widest text-foreground">
                      {router.routing_strategy === "slm"
                        ? "Finetuned SLM Router"
                        : router.routing_strategy === "custom"
                          ? "Custom"
                          : "Heuristic"}
                    </div>
                  </div>
                ),
                retention: (
                  <div className="flex flex-col items-end gap-2 text-right">
                    <span className="text-xs text-muted-foreground">
                      {router.zdr ? "Zero Data Retention" : "Stored Content"}
                    </span>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={
                        Boolean(router.deleted_at) || updatingRouterId === router.id
                      }
                      onClick={() =>
                        void onUpdateRouterRetention(router, !router.zdr)
                      }
                    >
                      {updatingRouterId === router.id
                        ? "Updating…"
                        : router.zdr
                          ? "Disable ZDR"
                          : "Enable ZDR"}
                    </Button>
                  </div>
                ),
              },
            }))}
          />
        </section>
      </div>
    </div>
  );
}

function Stat({
  label,
  value,
  emphasized,
}: {
  label: string;
  value: string;
  emphasized?: boolean;
}) {
  return (
    <div className="bg-card p-4">
      <div
        className={
          emphasized
            ? "text-xl font-medium tabular-nums tracking-tight"
            : "text-base font-medium tabular-nums"
        }
      >
        {value}
      </div>
      <div className="mt-1 text-[10px] uppercase tracking-widest text-muted-foreground">
        {label}
      </div>
    </div>
  );
}

function DetailRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <>
      <dt className="uppercase tracking-widest text-muted-foreground">
        {label}
      </dt>
      <dd className="min-w-0 truncate text-foreground">{value}</dd>
    </>
  );
}

type Header = { key: string; label: string; align?: "left" | "right" };
type Row = { key: string; cells: Record<string, ReactNode> };

function DataTable({
  headers,
  rows,
  empty,
}: {
  headers: Header[];
  rows: Row[];
  empty: string;
}) {
  if (rows.length === 0) {
    return <div className="py-2 text-sm text-muted-foreground">{empty}</div>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-border text-xs uppercase tracking-widest text-muted-foreground">
          <tr>
            {headers.map((header) => (
              <th
                key={header.key}
                className={
                  "py-2 pr-4 font-medium" +
                  (header.align === "right" ? " text-right" : "")
                }
              >
                {header.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((row) => (
            <tr key={row.key}>
              {headers.map((header) => (
                <td
                  key={header.key}
                  className={
                    "py-3 pr-4 align-middle" +
                    (header.align === "right" ? " text-right" : "")
                  }
                >
                  {row.cells[header.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function formatCount(value: number): string {
  return value.toLocaleString();
}
