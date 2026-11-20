import { afterEach, expect, test } from "bun:test";

import { HttpError } from "@mupt-ai/dari-gateway/http/errors";
import { hostedActivity } from "./hosted_activity";

const originalFetch = globalThis.fetch;
const originalBaseUrl = process.env.DARI_BACKEND_INTERNAL_URL;
const originalInternalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;

afterEach(() => {
  globalThis.fetch = originalFetch;
  process.env.DARI_BACKEND_INTERNAL_URL = originalBaseUrl;
  process.env.DARI_ROUTING_INTERNAL_TOKEN = originalInternalToken;
});

function controlPlane(answer: (path: string, body: Record<string, unknown>) => Response): void {
  process.env.DARI_BACKEND_INTERNAL_URL = "http://control-plane.test";
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  globalThis.fetch = (async (input, init) =>
    answer(new URL(String(input)).pathname, JSON.parse(String(init?.body)))) as typeof fetch;
}

const activity = () => hostedActivity({ DARI_ACTIVITY_DATABASE_URL: "postgres://reader@127.0.0.1:1/dari" });

test("needs its database", () => {
  expect(() => hostedActivity({})).toThrow("DARI_ACTIVITY_DATABASE_URL is not configured.");
});

test("the control plane says which organization a caller may read, or why not", async () => {
  const asked: Array<Record<string, unknown>> = [];
  controlPlane((path, body) => {
    expect(path).toBe("/internal/routing/activity/caller");
    asked.push(body);
    return body.token === "admin"
      ? Response.json({ organization_id: "org_1", user_id: "usr_1" })
      : Response.json({ detail: "User 'usr_2' cannot manage organization 'org_1'." }, { status: 403 });
  });
  const request = (token: string) =>
    new Request("http://routing.test/", { headers: { authorization: `Bearer ${token}` } });

  expect(await activity().authorize(request("admin"), "current")).toEqual({ organizationId: "org_1", userId: "usr_1" });
  expect(asked[0]).toEqual({ organization_ref: "current", token: "admin" });
  const refused = await activity().authorize(request("member"), "org_1").catch((error: unknown) => error);
  expect(refused).toBeInstanceOf(HttpError);
  expect(refused).toMatchObject({ status: 403, body: { detail: "User 'usr_2' cannot manage organization 'org_1'." } });
});

test("a payload the control plane does not have reads as none", async () => {
  controlPlane((_path, body) =>
    body.object_key === "stored" ? new Response("{}") : Response.json({ detail: "No payload is stored." }, { status: 404 }));

  expect(await activity().readBlob("bucket", "missing")).toBeNull();
  expect(new TextDecoder().decode((await activity().readBlob("bucket", "stored")) as ArrayBuffer)).toBe("{}");
});

test("an imported request is stored by the control plane, once", async () => {
  const asked: Array<Record<string, unknown>> = [];
  controlPlane((path, body) => {
    expect(path).toBe("/internal/routing/activity/imports");
    asked.push(body);
    if ((body.request as { request_id: string }).request_id === "imp_bad") {
      return Response.json({ detail: "request.status: Input should be 'completed'" }, { status: 422 });
    }
    return Response.json({ id: "rreq_1", created: asked.length === 1 });
  });
  const caller = { organizationId: "org_1", userId: "usr_1" };
  const importRequest = activity().importRequest!;

  expect(await importRequest(caller, { request_id: "imp_1" })).toBe(true);
  expect(await importRequest(caller, { request_id: "imp_1" })).toBe(false);
  expect(asked[0]).toEqual({ organization_id: "org_1", user_id: "usr_1", request: { request_id: "imp_1" } });
  const refused = await importRequest(caller, { request_id: "imp_bad" }).catch((error: unknown) => error);
  expect(refused).toMatchObject({ status: 422, body: { detail: "request.status: Input should be 'completed'" } });
});

test("a session's reported commits are stored by the control plane", async () => {
  const sent: Array<[string, Record<string, unknown>]> = [];
  controlPlane((path, body) => {
    sent.push([path, body]);
    return new Response(null, { status: 204 });
  });
  const commit = { kind: "commit", repository: "acme/web", branch: "fix", commit_sha: "f".repeat(40), number: null, title: null, ordinal: 0 } as const;
  await activity().saveSessionGitEvents({ organizationId: "org_1", sourceProtocol: "anthropic_messages", agentSessionId: "hconv_1", events: [commit] });
  expect(sent).toEqual([["/internal/routing/activity/git-events/session", {
    organization_id: "org_1", source_protocol: "anthropic_messages", agent_session_id: "hconv_1", events: [commit],
  }]]);
});
