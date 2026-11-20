import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getPullRequests,
  pullRequestPagePath,
  pullRequestPeopleLabel,
  type PullRequestsPage,
} from "@/lib/routingPullRequests";
import { errorMessage } from "@/lib/utils";
import { ActivitySearchField } from "@/routes/observability/ActivitySearchField";
import { PullRequestGithubLink } from "@/routes/observability/PullRequestLinks";
import { Panel } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatShortDate,
  formatUsd,
} from "@/routes/observability/activityMetrics";

const PAGE_SIZE = 20;
const SEARCH_SETTLE_MS = 250;

export function PullRequestsView({
  organizationId,
  refreshVersion,
}: {
  organizationId: string;
  refreshVersion: number;
}) {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const urlQuery = searchParams.get("q") ?? "";
  const page = Math.max(1, Number.parseInt(searchParams.get("page") ?? "1", 10) || 1);
  const [query, setQuery] = useState(urlQuery);
  const [data, setData] = useState<PullRequestsPage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setQuery(urlQuery), [urlQuery]);

  useEffect(() => {
    if (query === urlQuery) return;
    const timeout = window.setTimeout(() => {
      setSearchParams((current) => {
        const next = new URLSearchParams(current);
        if (query) next.set("q", query);
        else next.delete("q");
        next.delete("page");
        return next;
      }, { replace: true });
    }, SEARCH_SETTLE_MS);
    return () => window.clearTimeout(timeout);
  }, [query, setSearchParams, urlQuery]);

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError(null);
    getPullRequests(organizationId, {
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
      search: urlQuery.trim() || undefined,
      signal: controller.signal,
    })
      .then(setData)
      .catch((requestError: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(requestError));
      });
    return () => controller.abort();
  }, [organizationId, page, refreshVersion, urlQuery]);

  const goToPage = (next: number) =>
    setSearchParams((current) => {
      const params = new URLSearchParams(current);
      if (next === 1) params.delete("page");
      else params.set("page", String(next));
      return params;
    });

  return (
    <Panel>
      <div className="border-b border-border p-4">
        <ActivitySearchField
          id="pull-request-search"
          label="Search pull requests"
          value={query}
          onValueChange={setQuery}
          placeholder="Search Pull Requests…"
          controls="pull-request-table"
          className="lg:max-w-2xl"
        />
      </div>
      <table id="pull-request-table" className="w-full table-fixed text-left text-xs">
        <caption className="sr-only">Pull requests with linked agent sessions.</caption>
        <colgroup>
          {/* As wide as the longest pill needs; the pill's tooltip carries the title. */}
          <col className="w-52" />
          {/* People takes the rest of the row. */}
          <col className="hidden lg:table-column" />
          <col className="hidden w-20 sm:table-column" />
          <col className="hidden w-24 sm:table-column" />
          <col className="w-24" />
          <col className="hidden w-36 sm:table-column" />
        </colgroup>
        <thead className="border-b border-border bg-muted/20 text-xs text-muted-foreground">
          <tr>
            <th scope="col" className="px-4 py-3 font-normal">Pull Request</th>
            <th scope="col" className="hidden px-2 py-3 font-normal lg:table-cell">People</th>
            <th scope="col" className="hidden px-2 py-3 text-right font-normal sm:table-cell">Sessions</th>
            <th scope="col" className="hidden px-2 py-3 text-right font-normal sm:table-cell">Tokens</th>
            <th scope="col" className="px-2 py-3 text-right font-normal">Cost</th>
            <th scope="col" className="hidden px-3 py-3 text-right font-normal sm:table-cell">Last Activity</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {error ? (
            <tr>
              <td colSpan={6} className="px-4 py-10 text-center">
                <p className="text-sm text-foreground">Pull Requests Could Not Be Loaded</p>
                <p className="mt-1 text-pretty text-xs text-muted-foreground">{error}</p>
              </td>
            </tr>
          ) : data === null ? (
            Array.from({ length: 5 }, (_, index) => (
              <tr key={index}>
                <td colSpan={6} className="px-4 py-3">
                  <Skeleton className="h-8 w-full" />
                </td>
              </tr>
            ))
          ) : data.pull_requests.length === 0 ? (
            <tr>
              <td colSpan={6} className="px-4 py-10 text-center">
                <p className="text-sm text-foreground">No Pull Requests Found</p>
                <p className="mt-1 text-pretty text-xs text-muted-foreground">
                  Pull requests appear once an agent session opens one with <code className="font-mono">gh pr create</code> or pushes its branch.
                </p>
              </td>
            </tr>
          ) : (
            data.pull_requests.map((pr) => {
              const path = pullRequestPagePath(pr.repository, pr.number);
              return (
                <tr
                  key={`${pr.repository}#${pr.number}`}
                  className="group cursor-pointer hover:bg-muted/10"
                  onClick={() => navigate(path)}
                >
                  <th scope="row" className="min-w-0 px-4 py-2.5 font-normal">
                    <span className="flex min-h-11 min-w-0 items-center">
                      <PullRequestGithubLink pullRequest={pr} />
                    </span>
                  </th>
                  <td className="hidden truncate px-2 py-2.5 text-muted-foreground lg:table-cell">
                    {pullRequestPeopleLabel(pr.people)}
                  </td>
                  <td className="hidden px-2 py-2.5 text-right tabular-nums sm:table-cell">
                    {formatNumber(pr.conversation_count)}
                  </td>
                  <td className="hidden px-2 py-2.5 text-right tabular-nums sm:table-cell">
                    {formatNumber(pr.provider_total_tokens)}
                  </td>
                  <td className="px-2 py-2.5 text-right tabular-nums">
                    {formatUsd(Number(pr.provider_spend_usd ?? 0), true)}
                  </td>
                  <td className="hidden whitespace-nowrap px-3 py-2.5 text-right text-[11px] text-muted-foreground sm:table-cell">
                    {formatShortDate(pr.last_at)}
                  </td>
                </tr>
              );
            })
          )}
        </tbody>
      </table>
      {data && (page > 1 || data.next_offset !== null) ? (
        <div className="flex justify-center border-t border-border px-3 py-2 text-xs text-muted-foreground">
          <nav aria-label="Pull Requests Pagination" className="flex items-center gap-3">
            <Button type="button" variant="outline" size="sm" className="min-h-11" disabled={page === 1} onClick={() => goToPage(page - 1)}>
              Previous
            </Button>
            <span className="whitespace-nowrap tabular-nums text-foreground">Page {page}</span>
            <Button type="button" variant="outline" size="sm" className="min-h-11" disabled={data.next_offset === null} onClick={() => goToPage(page + 1)}>
              Next
            </Button>
          </nav>
        </div>
      ) : null}
    </Panel>
  );
}
