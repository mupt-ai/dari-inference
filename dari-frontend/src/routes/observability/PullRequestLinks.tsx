import { GitCommitHorizontal, GitPullRequest } from "lucide-react";
import { Link } from "react-router-dom";

import type { ConversationCommit, ConversationPullRequest } from "@/lib/routingConversations";
import { pullRequestPagePath, pullRequestShortLabel } from "@/lib/routingPullRequests";

// A GitHub-style pill: a bordered capsule with the reference's icon.
const pillClass =
  "inline-flex h-6 min-w-0 max-w-full items-center gap-1.5 rounded-full border border-border bg-foreground/[0.04] px-2.5 text-xs text-foreground transition-colors hover:border-foreground/40 hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

/** A pull request as `repo#123`, opening GitHub in a new tab. */
export function PullRequestGithubLink({
  pullRequest,
  className,
}: {
  pullRequest: ConversationPullRequest;
  className?: string;
}) {
  const title = pullRequest.title
    ? `${pullRequest.repository}#${pullRequest.number}: ${pullRequest.title}`
    : `${pullRequest.repository}#${pullRequest.number}`;
  return (
    <a
      href={pullRequest.url}
      target="_blank"
      rel="noreferrer"
      title={title}
      aria-label={pullRequestShortLabel(pullRequest)}
      // Stays a link inside clickable rows: it must not open the row's session.
      onClick={(event) => event.stopPropagation()}
      className={`${pillClass} ${className ?? ""}`}
    >
      <GitPullRequest className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
      {/* The repository gives way before the number does. */}
      <span className="flex min-w-0">
        <span className="truncate">{pullRequest.repository.split("/").pop()}</span>
        <span className="shrink-0 tabular-nums">#{pullRequest.number}</span>
      </span>
    </a>
  );
}

/** Table cell: the first pull request, then `+N` for the rest. */
export function PullRequestCell({ pullRequests }: { pullRequests: ConversationPullRequest[] }) {
  const [first, ...rest] = pullRequests;
  if (!first) return <span className="text-faint">—</span>;
  return (
    <span className="inline-flex min-w-0 max-w-full items-center gap-1 whitespace-nowrap">
      <PullRequestGithubLink pullRequest={first} />
      {rest.length > 0 ? (
        <span className="inline-flex h-6 shrink-0 items-center rounded-full border border-border px-2 text-xs tabular-nums text-muted-foreground">
          +{rest.length}
        </span>
      ) : null}
    </span>
  );
}

/** Every pull request of a session, each with a jump to its Activity page for those who have one. */
export function PullRequestList({
  pullRequests,
  showAllSessions,
}: {
  pullRequests: ConversationPullRequest[];
  showAllSessions: boolean;
}) {
  return (
    <ul className="flex min-w-0 flex-wrap gap-x-3 gap-y-1.5 text-xs">
      {pullRequests.map((pullRequest) => {
        const label = pullRequestShortLabel(pullRequest);
        return (
          <li key={`${pullRequest.repository}#${pullRequest.number}`} className="flex min-w-0 items-center gap-2.5">
            <PullRequestGithubLink pullRequest={pullRequest} />
            {showAllSessions ? (
              <Link
                to={pullRequestPagePath(pullRequest.repository, pullRequest.number)}
                aria-label={`Open ${label} In Activity`}
                className="shrink-0 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                All Sessions
              </Link>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

/** A session's commits, each its short sha opening GitHub in a new tab, with its branch. */
export function CommitList({ commits }: { commits: ConversationCommit[] }) {
  return (
    <ul className="flex min-w-0 flex-wrap gap-1.5 text-xs">
      {commits.map((commit) => (
        <li key={commit.sha} className="min-w-0">
          <a
            href={commit.url}
            target="_blank"
            rel="noreferrer"
            title={`${commit.repository}@${commit.sha}`}
            className={pillClass}
          >
            <GitCommitHorizontal className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="font-mono">{commit.sha.slice(0, 7)}</span>
            {commit.branch ? <span className="truncate text-muted-foreground">{commit.branch}</span> : null}
          </a>
        </li>
      ))}
    </ul>
  );
}
