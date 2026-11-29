import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RefreshCw, Search, Users as UsersIcon } from "lucide-react";

import {
  SortableTableHeader,
  type TableSort,
} from "@/components/SortableTableHeader";
import { HelpTooltip } from "@/components/EvalFormSections";
import { DropdownSelect } from "@/components/ui/dropdown-select";
import { Input } from "@/components/ui/input";
import { useProject } from "@/console/ConsoleShell";
import {
  ErrorNotice,
  PageTitle,
  PlanChip,
  compact,
  count,
  planTitle,
  useLoad,
} from "@/console/parts";
import { listLinkConnections, type LinkConnection } from "@/lib/link";
import { cn, formatDate } from "@/lib/utils";

type Column = "requests" | "tokens" | "last_used_at" | "connected_at";

function sortValue(connection: LinkConnection, column: Column): number {
  if (column === "requests" || column === "tokens") return connection[column];
  const at = column === "last_used_at" ? connection.last_used_at : connection.connected_at;
  return at ? Date.parse(at) : 0;
}

const relative = new Intl.RelativeTimeFormat("en-US", { numeric: "auto" });

// "3 hours ago", "yesterday": how long since a user's last request.
function since(iso: string): string {
  const seconds = (Date.parse(iso) - Date.now()) / 1000;
  const units: [Intl.RelativeTimeFormatUnit, number][] = [
    ["day", 86400],
    ["hour", 3600],
    ["minute", 60],
  ];
  for (const [unit, size] of units) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit);
  }
  return "Just now";
}

/**
 * The users who connected to the project: what each shares and has used. A
 * user is their connection; the console never learns who they are beyond
 * what the app already sees.
 */
export default function Users() {
  const { currentOrg, project } = useProject();
  const navigate = useNavigate();
  const { data: page, error, reload } = useLoad(
    () => listLinkConnections(currentOrg.id, project.client_id),
    [currentOrg.id, project.client_id],
  );
  const [query, setQuery] = useState("");
  const [plan, setPlan] = useState("all");
  const [sort, setSort] = useState<TableSort<Column>>({
    column: "connected_at",
    direction: "desc",
  });

  const planOptions = useMemo(() => {
    const titles = new Set(
      (page?.connections ?? []).flatMap((connection) => connection.plans.map(planTitle)),
    );
    return [
      { value: "all", label: "All Plans" },
      ...[...titles].sort().map((title) => ({ value: title, label: title })),
    ];
  }, [page]);

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const sign = sort.direction === "asc" ? 1 : -1;
    return (page?.connections ?? [])
      .filter(
        (connection) =>
          (plan === "all" || connection.plans.some((p) => planTitle(p) === plan)) &&
          (!needle ||
            connection.grant_id.toLowerCase().includes(needle) ||
            connection.plans.some((p) =>
              `${planTitle(p)} ${p.label ?? ""}`.toLowerCase().includes(needle),
            )),
      )
      .sort((a, b) => sign * (sortValue(a, sort.column) - sortValue(b, sort.column)));
  }, [page, query, plan, sort]);

  const onSort = (column: Column) =>
    setSort((current) => ({
      column,
      direction:
        current.column === column && current.direction === "desc" ? "asc" : "desc",
    }));
  // `wide`: a column a phone leaves out.
  const header = (
    column: Column,
    label: string,
    { align = "left", wide = false }: { align?: "left" | "right"; wide?: boolean } = {},
  ) => (
    <SortableTableHeader
      column={column}
      label={label}
      sort={sort}
      defaultDirection="desc"
      align={align}
      onSort={onSort}
      className={cn("px-1 font-medium", wide && "hidden sm:table-cell")}
    />
  );

  return (
    <>
      <PageTitle>Users</PageTitle>
      {error ? (
        <ErrorNotice>{error}</ErrorNotice>
      ) : (
        <div className="border border-border bg-card">
          <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2.5">
            <div className="relative w-full sm:w-auto sm:flex-1 sm:max-w-xs">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-faint"
                aria-hidden="true"
              />
              <Input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search by ID or account"
                aria-label="Search Users"
                className="h-8 pl-8"
              />
            </div>
            <DropdownSelect
              value={plan}
              onValueChange={setPlan}
              options={planOptions}
              ariaLabel="Plan"
              className="h-8 min-w-[9rem]"
            />
            <div className="ml-auto flex items-center gap-3">
              {page ? (
                <span className="text-[13px] tabular-nums text-muted-foreground">
                  {count.format(page.total)} {page.total === 1 ? "User" : "Users"}
                </span>
              ) : null}
              <button
                type="button"
                aria-label="Refresh"
                onClick={reload}
                className="inline-flex size-8 items-center justify-center rounded-md border border-input text-muted-foreground hover:border-foreground/40 hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs text-faint">
                  <th scope="col" className="px-3 py-2 font-medium">
                    <span className="inline-flex items-center gap-1.5">
                      User
                      <HelpTooltip label="About Users" compact>
                        A user is named by their connection id, the grant id
                        your app also holds. Dari does not share who they are.
                      </HelpTooltip>
                    </span>
                  </th>
                  <th scope="col" className="hidden px-3 py-2 font-medium sm:table-cell">
                    Connected Plans
                  </th>
                  {header("requests", "Requests", { align: "right" })}
                  {header("tokens", "Tokens", { align: "right", wide: true })}
                  {header("last_used_at", "Last Used")}
                  {header("connected_at", "Connected", { wide: true })}
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {page === null ? (
                  <tr>
                    <td colSpan={6} className="px-3 py-10 text-center text-muted-foreground">
                      Loading…
                    </td>
                  </tr>
                ) : rows.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-3 py-16">
                      <div className="flex flex-col items-center text-center">
                        <UsersIcon className="size-5 text-faint" aria-hidden="true" />
                        <h2 className="mt-3 text-sm font-medium">
                          {page.connections.length === 0 ? "No Users Yet" : "No Matching Users"}
                        </h2>
                        <p className="mt-1 text-[13px] text-muted-foreground">
                          {page.connections.length === 0
                            ? `A user appears here once they connect to ${project.name}.`
                            : "Try another search or plan."}
                        </p>
                      </div>
                    </td>
                  </tr>
                ) : (
                  rows.map((connection) => {
                    const to = `/projects/${project.client_id}/users/${connection.grant_id}`;
                    const plans =
                      connection.plans.length === 0 ? (
                        <span className="text-muted-foreground">None</span>
                      ) : (
                        connection.plans.map((p, index) => <PlanChip key={index} plan={p} />)
                      );
                    return (
                      <tr
                        key={connection.grant_id}
                        onClick={() => navigate(to)}
                        className="cursor-pointer transition-colors hover:bg-accent"
                      >
                        <td className="px-3 py-2.5">
                          <Link
                            to={to}
                            onClick={(event) => event.stopPropagation()}
                            className="whitespace-nowrap rounded-sm font-mono text-xs text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                          >
                            {connection.grant_id}
                          </Link>
                          {/* A phone shows the plans under the user, not in a column. */}
                          <div className="mt-1.5 flex flex-wrap gap-1 sm:hidden">{plans}</div>
                        </td>
                        <td className="hidden px-3 py-2 sm:table-cell">
                          <div className="flex flex-wrap gap-1">{plans}</div>
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {count.format(connection.requests)}
                        </td>
                        <td
                          className="hidden px-3 py-2 text-right tabular-nums sm:table-cell"
                          title={count.format(connection.tokens)}
                        >
                          {compact.format(connection.tokens)}
                        </td>
                        <td
                          className="whitespace-nowrap px-3 py-2 text-muted-foreground"
                          title={connection.last_used_at ?? undefined}
                        >
                          {connection.last_used_at ? since(connection.last_used_at) : "Never"}
                        </td>
                        <td className="hidden whitespace-nowrap px-3 py-2 text-muted-foreground sm:table-cell">
                          {formatDate(connection.connected_at)}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
          {page && page.total > page.connections.length ? (
            <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
              Showing the newest {count.format(page.connections.length)} of{" "}
              {count.format(page.total)} users.
            </p>
          ) : null}
        </div>
      )}
    </>
  );
}
