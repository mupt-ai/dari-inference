import { expect, test } from "bun:test";

import { resolveDiffs, resolveMode, shadowResolve } from "./shadow";

test("the resolve mode defaults to the control plane and refuses an unknown value", () => {
  expect(resolveMode({})).toBe("python");
  expect(resolveMode({ DARI_ROUTING_RESOLVE_MODE: " direct " })).toBe("direct");
  expect(() => resolveMode({ DARI_ROUTING_RESOLVE_MODE: "both" })).toThrow("Unknown DARI_ROUTING_RESOLVE_MODE");
});

test("diffs compare secrets by digest and never show them", () => {
  const answer = (key: string, token: string, models: string[]) => ({
    status: 200,
    body: {
      enabled_models: models,
      provider_keys: { openai: key },
      provider_credentials: { m: { apiKey: token, subscription: "openai_codex" } },
      provider_auth: { "amazon-bedrock": { type: "aws_sigv4", secret_access_key: key, region: "us-east-1" } },
    },
  });
  expect(resolveDiffs(answer("sk-1", "tok", ["a"]), answer("sk-1", "tok", ["a"]))).toEqual([]);
  const diffs = resolveDiffs(answer("sk-1", "tok-1", ["a"]), answer("sk-2", "tok-2", ["a", "b"]));
  expect(diffs.map((diff) => diff.path)).toEqual([
    "body.enabled_models.length",
    "body.provider_auth.amazon-bedrock.secret_access_key",
    "body.provider_credentials.m.apiKey",
    "body.provider_keys.openai",
  ]);
  expect(JSON.stringify(diffs)).not.toMatch(/sk-1|sk-2|tok-1|tok-2/);
  expect(resolveDiffs({ status: 200, body: { a: null } }, { status: 200, body: {} })).toHaveLength(1);
});

test("one shadow resolve runs at a time, and its failure never reaches the caller", async () => {
  let release = () => {};
  const first = shadowResolve("rtr", { status: 200, body: {} }, () =>
    new Promise((resolve) => {
      release = () => resolve({ status: 200, body: { extra: 1 } });
    }));
  expect(shadowResolve("rtr", { status: 200, body: {} }, async () => ({ status: 200, body: {} }))).toBeNull();
  release();
  expect(await first).toEqual([{ path: "body.extra", python: undefined, direct: 1 }]);
  expect(await shadowResolve("rtr", { status: 200, body: {} }, async () => {
    throw new Error("boom");
  })).toBeNull();
});
