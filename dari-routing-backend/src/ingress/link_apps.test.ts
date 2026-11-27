import { afterEach, expect, test } from "bun:test";
import { linkHash } from "@mupt-ai/dari-gateway/link/grants";
import { handleLinkAppCheck, handleLinkAppNew, handleLinkClientSecretNew } from "./link_apps";

const originalToken = process.env.DARI_ROUTING_INTERNAL_TOKEN;

afterEach(() => {
  if (originalToken === undefined) delete process.env.DARI_ROUTING_INTERNAL_TOKEN;
  else process.env.DARI_ROUTING_INTERNAL_TOKEN = originalToken;
});

function request(path: string, body: unknown, token = "internal") {
  return new Request(`https://routing.dari.dev${path}`, {
    method: "POST",
    headers: { "X-Dari-Internal-Token": token },
    body: JSON.stringify(body),
  });
}

test("the console's apps are made as the gateway's registration makes them", async () => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  const made = await (await handleLinkAppNew(request("/internal/link/apps/new", {
    name: " Notes ",
    redirect_uris: ["https://notes.example/cb", "https://notes.example/cb"],
    confidential: true,
  }))).json();
  expect(made).toEqual({
    client_id: expect.stringMatching(/^lnk_[0-9a-f]{32}$/),
    name: "Notes",
    redirect_uris: ["https://notes.example/cb"],
    client_secret: expect.stringMatching(/^dlk_cs_/),
    client_secret_hash: linkHash(made.client_secret),
  });
  const open = await (await handleLinkAppNew(request("/internal/link/apps/new", {
    name: "CLI",
    redirect_uris: ["http://localhost:8787/cb"],
  }))).json();
  expect([open.client_secret, open.client_secret_hash]).toEqual([null, null]);

  // What registration refuses is refused here too.
  const refused = await handleLinkAppNew(request("/internal/link/apps/new", { name: "Bad", redirect_uris: ["http://evil.example/cb"] }));
  expect(refused.status).toBe(400);
  expect((await refused.json()).error.param).toBe("redirect_uris");

  // A change to an app is checked the same way.
  const changed = await (await handleLinkAppCheck(request("/internal/link/apps/check", {
    name: " Notes 2 ",
    redirect_uris: ["https://notes.example/new", "https://notes.example/new"],
  }))).json();
  expect(changed).toEqual({ name: "Notes 2", redirect_uris: ["https://notes.example/new"] });
  const bad = await handleLinkAppCheck(request("/internal/link/apps/check", { name: "Notes", redirect_uris: [] }));
  expect((await bad.json()).error.param).toBe("redirect_uris");

  const secret = await (await handleLinkClientSecretNew(request("/internal/link/client-secrets/new", {}))).json();
  expect(secret.client_secret_hash).toBe(linkHash(secret.client_secret));
});

test("refuses callers without the internal token", async () => {
  process.env.DARI_ROUTING_INTERNAL_TOKEN = "internal";
  for (const response of [
    await handleLinkAppNew(request("/internal/link/apps/new", { name: "Notes", redirect_uris: ["https://n.example/cb"] }, "wrong")),
    await handleLinkAppCheck(request("/internal/link/apps/check", { name: "Notes", redirect_uris: ["https://n.example/cb"] }, "wrong")),
    await handleLinkClientSecretNew(request("/internal/link/client-secrets/new", {}, "wrong")),
  ]) {
    expect(response.status).toBe(401);
  }
});
