import { expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import type { RoutingConversationSkillEvent } from "../src/lib/routingConversations";
import {
  ConversationSkillActivity,
  ConversationSkillSummary,
} from "../src/routes/observability/ConversationSkillActivity";

const skillUse: RoutingConversationSkillEvent = {
  event_type: "skill_use",
  capability_id: "unattributed:name:thermo-nuclear-code-quality-review",
  observed_name: "thermo-nuclear-code-quality-review",
  skill_version: null,
  evidence_source: "skill_command_expansion",
};

const skillRead: RoutingConversationSkillEvent = {
  ...skillUse,
  event_type: "skill_load",
  skill_version: "2",
  evidence_source: "skill_file_read",
};

test("summarizes skill uses and file reads on a conversation step", () => {
  const markup = renderToStaticMarkup(
    <ConversationSkillSummary events={[skillUse, skillRead]} />,
  );

  expect(markup).toContain("Skill Use: thermo-nuclear-code-quality-review");
  expect(markup).toContain("Skill File Read: thermo-nuclear-code-quality-review");
});

test("groups repeated skill observations in expanded activity", () => {
  const markup = renderToStaticMarkup(
    <MemoryRouter initialEntries={["/activity/conversations/rreq_1?range=1d"]}>
      <ConversationSkillActivity events={[skillUse, skillUse, skillRead]} />
    </MemoryRouter>,
  );

  expect(markup).toContain("Skill Activity - <span class=\"tabular-nums\">3</span> Events");
  expect(markup).toContain("2 Events");
  expect(markup).toContain("Skill File Read · Version 2");
  expect(markup).not.toContain("<details open");
  expect(markup).toContain(
    "/activity/skills?range=1d&amp;focus_skill=thermo-nuclear-code-quality-review",
  );
});

test("omits skill UI when a step has no observations", () => {
  expect(renderToStaticMarkup(<ConversationSkillSummary events={[]} />)).toBe("");
  expect(
    renderToStaticMarkup(
      <MemoryRouter>
        <ConversationSkillActivity events={undefined} />
      </MemoryRouter>,
    ),
  ).toBe(
    "",
  );
});
