import { expect, mock, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";

import {
  activityFilterSearchParams,
  activityFiltersFromSearchParams,
} from "../src/routes/observability/activityFilterParams";
import { CHAT_ACTIVITY_SOURCE_PROTOCOLS } from "../src/lib/routingActivitySources";

mock.module("@/lib/utils", () => ({
  cn: (...values: Array<string | false | null | undefined>) =>
    values.filter(Boolean).join(" "),
  errorMessage: (error: unknown) => String(error),
}));
mock.module("@/lib/routingActivitySources", () => ({
  CHAT_ACTIVITY_SOURCE_PROTOCOLS,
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
const { activitySourceProtocolsForView, activityViewForPath } = activityViews;

test("preserves supported source selection and narrows only remaining Chat-only tabs", () => {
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
});

test("resolves Activity paths and source capabilities from one view definition", () => {
  expect(activityViewForPath("/activity/").id).toBe("overview");
  expect(activityViewForPath("/activity/conversations").id).toBe(
    "conversations",
  );
  expect(
    activityViewForPath("/activity/conversations/conversation-ref").id,
  ).toBe("conversations");
  expect(
    activitySourceProtocolsForView("people", [
      "openai_responses",
      "anthropic_messages",
    ]),
  ).toEqual(["openai_chat"]);
  expect(
    activitySourceProtocolsForView("conversations", [
      "openai_responses",
      "anthropic_messages",
    ]),
  ).toEqual(["openai_responses", "anthropic_messages"]);
  expect(
    activitySourceProtocolsForView("tools", [
      "openai_responses",
      "anthropic_messages",
    ]),
  ).toEqual(["openai_responses", "anthropic_messages"]);
});
