import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import type { ConversationPullRequest } from "../src/lib/routingConversations";

// Runtime `@/` imports do not resolve under `bun test`, so these modules are
// mocked before the code under test is loaded, as the other suites do.
mock.module("@/lib/api", () => ({ activityFetch: () => Promise.reject(new Error("unused")) }));

const routingPullRequests = await import("../src/lib/routingPullRequests");
mock.module("@/lib/routingPullRequests", () => routingPullRequests);
const { pullRequestPagePath, pullRequestPeopleLabel, pullRequestShortLabel } = routingPullRequests;
const { CommitList, PullRequestCell, PullRequestList } = await import(
  "../src/routes/observability/PullRequestLinks"
);
const { activityViewForPath } = await import("../src/routes/observability/activityViews");

test("pull request pages live under Activity at owner/repo/number", () => {
  const path = pullRequestPagePath("mupt-ai/dari-mono", 1216);
  expect(path).toBe("/activity/pull-requests/mupt-ai/dari-mono/1216");
  expect(activityViewForPath(path).id).toBe("pull-requests");
});

test("lists named people and falls back when none are known", () => {
  expect(
    pullRequestPeopleLabel([
      { user_id: "usr_1", name: "Ada" },
      { user_id: null, name: null },
      { user_id: "usr_2", name: "Grace" },
    ]),
  ).toBe("Ada, Grace");
  expect(pullRequestPeopleLabel([{ user_id: null, name: null }])).toBe("Shared / Unassigned");
});

const pullRequest = (number: number): ConversationPullRequest => ({
  repository: "mupt-ai/dari-mono",
  number,
  url: `https://github.com/mupt-ai/dari-mono/pull/${number}`,
  title: `PR ${number}`,
});

test("a pull request cell links the first PR to GitHub in a new tab and counts the rest", () => {
  const markup = renderToStaticMarkup(
    <MemoryRouter>
      <PullRequestCell pullRequests={[pullRequest(1216), pullRequest(1217)]} />
    </MemoryRouter>,
  );
  expect(markup).toContain('href="https://github.com/mupt-ai/dari-mono/pull/1216"');
  expect(markup).toContain('target="_blank"');
  expect(markup).toContain(">dari-mono<");
  expect(markup).toContain(">#1216<");
  expect(markup).toContain("+1");
  expect(markup).not.toContain("pull/1217");
});

test("a session without pull requests shows an empty cell", () => {
  const markup = renderToStaticMarkup(
    <MemoryRouter>
      <PullRequestCell pullRequests={[]} />
    </MemoryRouter>,
  );
  expect(markup).not.toContain("<a");
});

test("a session's pull requests link to GitHub and into Activity", () => {
  const markup = renderToStaticMarkup(
    <MemoryRouter>
      <PullRequestList pullRequests={[pullRequest(1216)]} showAllSessions />
    </MemoryRouter>,
  );
  expect(markup).toContain("https://github.com/mupt-ai/dari-mono/pull/1216");
  expect(markup).toContain('href="/activity/pull-requests/mupt-ai/dari-mono/1216"');
});

test("a member's session links its pull requests to GitHub only", () => {
  const markup = renderToStaticMarkup(
    <MemoryRouter>
      <PullRequestList pullRequests={[pullRequest(1216)]} showAllSessions={false} />
    </MemoryRouter>,
  );
  expect(markup).toContain("https://github.com/mupt-ai/dari-mono/pull/1216");
  expect(markup).not.toContain("/activity/pull-requests/");
});

test("a pull request label falls back to the number when it has no title", () => {
  expect(pullRequestShortLabel({ repository: "mupt-ai/dari-mono", number: 7 })).toBe("dari-mono#7");
});

test("a session's commits link to GitHub by short sha, with their branch", () => {
  const sha = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d";
  const markup = renderToStaticMarkup(
    <CommitList commits={[{
      repository: "mupt-ai/dari-mono", sha, branch: "fix-login",
      url: `https://github.com/mupt-ai/dari-mono/commit/${sha}`, reported_at: "2026-11-17T00:00:00Z",
    }]} />,
  );
  expect(markup).toContain(`href="https://github.com/mupt-ai/dari-mono/commit/${sha}"`);
  expect(markup).toContain(">1a2b3c4<");
  expect(markup).toContain("fix-login");
});
