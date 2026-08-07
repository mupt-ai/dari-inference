import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";

import {
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
} from "../src/routes/observability/activityFilterParams";

mock.module("@/lib/utils", () => ({
  cn: (...values: Array<string | false | null | undefined>) =>
    values.filter(Boolean).join(" "),
  errorMessage: (error: unknown) => String(error),
}));
mock.module("@/routes/observability/activityFilterState", () => ({
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
  routingQueryFilters: () => ({}),
}));

const activityViews = await import(
  "../src/routes/observability/activityViews"
);
mock.module("@/routes/observability/activityViews", () => activityViews);

const { ActivityTabs } = await import(
  "../src/routes/observability/ActivityTabs"
);
const { activityViewForPath } = activityViews;

test("preserves source selection across every Activity tab", () => {
  const markup = renderToStaticMarkup(
    <StaticRouter
      location={
        "/activity?router=rtr_123&source_scope=openai_responses&source_scope=anthropic_messages"
      }
    >
      <ActivityTabs />
    </StaticRouter>,
  );

  expect(markup).toContain(
    'href="/activity/tools?router=rtr_123&amp;source_scope=openai_responses&amp;source_scope=anthropic_messages"',
  );
  expect(markup).toContain(
    'href="/activity/conversations?router=rtr_123&amp;source_scope=openai_responses&amp;source_scope=anthropic_messages"',
  );
  expect(markup).toContain(
    'href="/activity/people?router=rtr_123&amp;source_scope=openai_responses&amp;source_scope=anthropic_messages"',
  );
  expect(markup).toContain(
    'href="/activity/routing?router=rtr_123&amp;source_scope=openai_responses&amp;source_scope=anthropic_messages"',
  );
});

test("resolves Activity paths from one view definition", () => {
  expect(activityViewForPath("/activity/").id).toBe("overview");
  expect(activityViewForPath("/activity/conversations").id).toBe(
    "conversations",
  );
  expect(
    activityViewForPath("/activity/conversations/conversation-ref").id,
  ).toBe("conversations");
});
