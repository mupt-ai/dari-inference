import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";

import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { eligibleConversationTitleGeneration, recordConversationTitle } from "./conversation_titles";

describeWithDatabase("conversation titles", () => {
  let admin: SQL;
  let writer: SQL;
  let db: RoutingDb;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    db = { run: (use) => use(writer), close: async () => {} };
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  async function seedConversation(zdr = false) {
    const { organizationId, userId } = await seedOrganization(admin);
    const routerId = newId("rtr");
    await admin`
      INSERT INTO model_routers (id, organization_id, name, provider_names, created_by_user_id, zdr)
      VALUES (${routerId}, ${organizationId}, 'Router', '[]', ${userId}, ${zdr})
    `;
    let turn = 0;
    /** One stored request in the conversation, one second after the last. */
    const request = async (kind: "user_message" | "tool_continuation", title: string | null = null) => {
      const id = newId("rreq");
      turn += 1;
      await admin`
        INSERT INTO routing_requests (
          id, organization_id, router_id, request_id, stream, status, message_count, has_tools,
          instructions_present, received_at, source_protocol, conversation_id, request_kind, conversation_title
        ) VALUES (
          ${id}, ${organizationId}, ${routerId}, ${crypto.randomUUID()}, false, 'completed', 1, false,
          false, ${new Date(Date.UTC(2026, 10, 23, 10, 0, turn)).toISOString()}::timestamptz, 'openai_chat', 'conv-1',
          ${kind}, ${title}
        )
      `;
      return id;
    };
    return request;
  }

  const titleOf = async (id: string) =>
    (await admin`SELECT conversation_title FROM routing_requests WHERE id = ${id}`)[0].conversation_title;

  test("an untitled conversation gets one title, normalized for display", async () => {
    const request = await seedConversation();
    const first = await request("user_message");
    const second = await request("tool_continuation");

    expect(await eligibleConversationTitleGeneration(db, second, "initial_candidate")).toBe("initial");
    expect(await recordConversationTitle(db, second, "  Fix\tthe\u202e  login  bug ")).toBe(true);
    expect(await titleOf(second)).toBe("Fix the login bug");

    expect(await eligibleConversationTitleGeneration(db, first, "user_turn")).toBeNull();
    expect(await recordConversationTitle(db, first, "Another title")).toBe(false);
    expect(await titleOf(first)).toBeNull();
  });

  test("a titled conversation is retitled once at its tenth user turn", async () => {
    const request = await seedConversation();
    await request("user_message", "Early title");
    for (let turn = 2; turn < 10; turn += 1) await request("user_message");
    const tenth = await request("user_message");

    expect(await eligibleConversationTitleGeneration(db, tenth, "initial_candidate")).toBeNull();
    expect(await eligibleConversationTitleGeneration(db, tenth, "user_turn")).toBe("refresh");
    expect(await recordConversationTitle(db, tenth, "Later title")).toBe(true);
    expect(await eligibleConversationTitleGeneration(db, tenth, "user_turn")).toBeNull();
  });

  test("a ZDR router's conversations are never titled", async () => {
    const request = await seedConversation(true);
    const id = await request("user_message");

    expect(await eligibleConversationTitleGeneration(db, id, "user_turn")).toBeNull();
    expect(await recordConversationTitle(db, id, "Secret")).toBe(false);
  });

  test("concurrent titles for one conversation store one", async () => {
    const request = await seedConversation();
    const first = await request("user_message");
    const second = await request("user_message");

    const stored = await Promise.all([
      recordConversationTitle(db, first, "First"),
      recordConversationTitle(db, second, "Second"),
    ]);

    expect(stored.filter(Boolean)).toHaveLength(1);
  });
});
