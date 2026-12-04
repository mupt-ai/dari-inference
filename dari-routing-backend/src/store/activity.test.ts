import type { SQL } from "bun";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { HttpError } from "@mupt-ai/dari-gateway/http/errors";

import { InvalidSupabaseToken } from "../auth/supabase_jwt";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { activityCaller, saveSessionGitEvents } from "./activity";

const JWT = "header.payload.signature";

describeWithDatabase("activity store", () => {
  let admin: SQL;
  let writer: SQL;
  let writerDb: RoutingDb;
  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    writerDb = { run: (use) => use(writer), close: async () => {} };
  });
  afterAll(async () => {
    await admin.close();
    await writer.close();
  });

  const verifierFor = (subject: string | null) => () => async () => {
    if (subject === null) throw new InvalidSupabaseToken("bad");
    return subject;
  };
  const refusal = async (promise: Promise<unknown>) => {
    const error = await promise.catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(HttpError);
    return { status: (error as HttpError).status, detail: (error as { body: { detail: string } }).body.detail };
  };
  const addMember = async (organizationId: string, role: string) => {
    const userId = newId("usr");
    await admin`INSERT INTO users (id, supabase_user_id, email) VALUES (${userId}, ${`sb_${userId}`}, ${`${userId}@example.test`})`;
    await admin`INSERT INTO organization_memberships (organization_id, user_id, role) VALUES (${organizationId}, ${userId}, ${role})`;
    return userId;
  };

  test("an owner's session reads their organization", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    expect(await activityCaller(writerDb, verifierFor(userId), organizationId, JWT)).toEqual({ organizationId, userId, ownOnly: false });
  });

  test("an org management key reads its own organization as current", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const id = newId("oak");
    const plaintext = `dak_${id}`;
    const hash = new Bun.CryptoHasher("sha256").update(plaintext, "utf8").digest("hex");
    await admin`
      INSERT INTO organization_api_keys (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id)
      VALUES (${id}, ${organizationId}, 'Test', ${id}, ${hash}, 'MANUAL', 'management', ${userId})
    `;
    expect(await activityCaller(writerDb, verifierFor(null), "current", plaintext)).toEqual({ organizationId, userId, ownOnly: false });
    expect(await refusal(activityCaller(writerDb, verifierFor(null), "current", "dak_unknown"))).toEqual({
      status: 401,
      detail: "Missing or invalid API key",
    });
  });

  test("a member is admitted to their own sessions only", async () => {
    const { organizationId } = await seedOrganization(admin);
    const member = await addMember(organizationId, "MEMBER");
    expect(await activityCaller(writerDb, verifierFor(`sb_${member}`), organizationId, JWT)).toEqual({
      organizationId,
      userId: member,
      ownOnly: true,
    });
  });

  test("callers outside the organization are refused with the API's detail", async () => {
    const { organizationId } = await seedOrganization(admin);
    const stranger = await addMember((await seedOrganization(admin)).organizationId, "OWNER");

    expect(await refusal(activityCaller(writerDb, verifierFor(null), organizationId, JWT))).toEqual({
      status: 401,
      detail: "Missing or invalid user session",
    });
    expect(await refusal(activityCaller(writerDb, verifierFor(null), organizationId, ""))).toMatchObject({ status: 401 });
    expect(await refusal(activityCaller(writerDb, verifierFor("sb_nobody"), organizationId, JWT))).toEqual({
      status: 403,
      detail: "User has not been bootstrapped yet. Call POST /v1/me/bootstrap first.",
    });
    expect(await refusal(activityCaller(writerDb, verifierFor(`sb_${stranger}`), organizationId, JWT))).toEqual({
      status: 403,
      detail: `User '${stranger}' cannot access organization '${organizationId}'.`,
    });
    expect(await refusal(activityCaller(writerDb, verifierFor(`sb_${stranger}`), "org_missing", JWT))).toEqual({
      status: 404,
      detail: "Unknown organization 'org_missing'.",
    });
  });

  test("a session's commits are stored once", async () => {
    const { organizationId } = await seedOrganization(admin);
    const commit = (sha: string, ordinal: number) =>
      ({ kind: "commit", repository: "acme/web", branch: "fix", commit_sha: sha, number: 7, title: "Fix", ordinal }) as const;
    const write = { organizationId, sourceProtocol: "anthropic_messages", agentSessionId: "hconv_1" };

    await saveSessionGitEvents(writer, { ...write, events: [commit("a".repeat(40), 0)] });
    await saveSessionGitEvents(writer, { ...write, events: [commit("a".repeat(40), 0), commit("b".repeat(40), 1)] });

    const rows = await admin`
      SELECT routing_request_id, source_protocol, agent_session_id, kind, repository, number, title, branch, commit_sha, ordinal
      FROM routing_git_events WHERE organization_id = ${organizationId} ORDER BY commit_sha
    `;
    expect(rows).toEqual([
      { routing_request_id: null, source_protocol: "anthropic_messages", agent_session_id: "hconv_1", kind: "commit",
        repository: "acme/web", number: 7, title: "Fix", branch: "fix", commit_sha: "a".repeat(40), ordinal: 0 },
      { routing_request_id: null, source_protocol: "anthropic_messages", agent_session_id: "hconv_1", kind: "commit",
        repository: "acme/web", number: 7, title: "Fix", branch: "fix", commit_sha: "b".repeat(40), ordinal: 1 },
    ]);
  });
});
