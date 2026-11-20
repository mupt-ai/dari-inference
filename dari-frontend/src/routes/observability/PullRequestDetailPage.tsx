import { useEffect, useState } from "react";
import {
  ArrowLeft,
  CircleDollarSign,
  ExternalLink,
  Hash,
  Users,
  Workflow,
} from "lucide-react";
import { Link, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";

import { Skeleton } from "@/components/ui/skeleton";
import {
  getPullRequest,
  pullRequestPeopleLabel,
  type PullRequestDetail,
} from "@/lib/routingPullRequests";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";
import { EmptyState, MetricBand, Panel } from "@/routes/observability/activityComponents";
import {
  formatNumber,
  formatShortDate,
  formatUsd,
} from "@/routes/observability/activityMetrics";
import { ConversationTable } from "@/routes/observability/ConversationsView";

export default function PullRequestDetailPage() {
  const ctx = useOutletContext<AppContext>();
  const navigate = useNavigate();
  const location = useLocation();
  const { owner = "", repo = "", number = "" } = useParams();
  const repository = `${owner}/${repo}`;
  const prNumber = Number.parseInt(number, 10);
  const [detail, setDetail] = useState<PullRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setDetail(null);
    setError(null);
    if (!Number.isSafeInteger(prNumber)) {
      setError("This is not a pull request number.");
      return;
    }
    getPullRequest(ctx.currentOrg.id, repository, prNumber, controller.signal)
      .then(setDetail)
      .catch((requestError: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(requestError));
      });
    return () => controller.abort();
  }, [ctx.currentOrg.id, repository, prNumber]);

  const pr = detail?.pull_request;
  return (
    <div className="min-w-0 px-4 pt-5 pb-10 sm:px-6 sm:pt-6 sm:pb-10">
      <div className="mx-auto w-full max-w-[1120px] space-y-5">
        <Link
          to="/activity/pull-requests"
          className="-ml-2 inline-flex h-8 items-center gap-2 rounded-md px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" />
          Back To Pull Requests
        </Link>
        {error ? (
          <EmptyState title="Pull Request Could Not Be Loaded" description={error} />
        ) : !pr || !detail ? (
          <div className="space-y-5" aria-label="Loading Pull Request">
            <Skeleton className="h-6 w-2/3" />
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : (
          <>
            <header>
              <code className="font-mono text-xs text-muted-foreground">{pr.repository}</code>
              <h1 className="mt-1 flex items-center gap-2 text-balance text-base font-medium sm:text-lg">
                <a
                  href={pr.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex min-w-0 items-center gap-2 hover:text-brand"
                >
                  <span className="tabular-nums text-muted-foreground">#{pr.number}</span>
                  {pr.title ? <span className="min-w-0">{pr.title}</span> : null}
                  <ExternalLink className="size-3.5 shrink-0 text-faint" aria-hidden="true" />
                </a>
              </h1>
              <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs">
                <div className="flex min-w-0 items-center gap-2">
                  <dt className="text-faint">Branch</dt>
                  <dd className="min-w-0 truncate">
                    {pr.branch ? (
                      <code className="font-mono text-muted-foreground">{pr.branch}</code>
                    ) : (
                      <span className="text-muted-foreground">Unknown</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center gap-2">
                  <dt className="text-faint">Opened</dt>
                  <dd className="tabular-nums text-muted-foreground">{formatShortDate(pr.opened_at)}</dd>
                </div>
              </dl>
            </header>
            <MetricBand
              metrics={[
                { label: "Agent Sessions", value: formatNumber(pr.conversation_count), icon: Hash },
                { label: "Model Steps", value: formatNumber(pr.model_steps), icon: Workflow },
                { label: "Tokens", value: formatNumber(pr.provider_total_tokens), icon: Workflow },
                {
                  label: "Provider Spend",
                  value: formatUsd(Number(pr.provider_spend_usd ?? 0), true),
                  icon: CircleDollarSign,
                },
                { label: "People", value: formatNumber(pr.people.length), detail: pullRequestPeopleLabel(pr.people), icon: Users },
              ]}
            />
            <Panel>
              <ConversationTable
                page={detail}
                conversations={detail.conversations}
                error={null}
                showPullRequests={false}
                onOpen={(conversation) =>
                  navigate(
                    `/activity/conversations/${encodeURIComponent(conversation.conversation_ref)}`,
                    { state: { returnTo: `${location.pathname}${location.search}` } },
                  )
                }
              />
            </Panel>
          </>
        )}
      </div>
    </div>
  );
}
