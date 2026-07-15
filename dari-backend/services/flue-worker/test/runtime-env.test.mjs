import { createHmac } from "node:crypto";
import assert from "node:assert/strict";
import test from "node:test";

import { buildRuntimeEnv } from "../dist/runtime-env.js";

const baseMessage = {
  sessionId: "ses_123",
  organizationId: "org_123",
  userId: "usr_123",
  manifest: { name: "chat" },
};

function resolver(values) {
  return async (names) => new Map(names.filter((name) => Object.hasOwn(values, name)).map((name) => [name, values[name]]));
}

test("runtime env does not include ambient provider keys", async () => {
  process.env.OPENROUTER_API_KEY = "ambient-openrouter";
  process.env.OPENAI_API_KEY = "ambient-openai";
  process.env.ANTHROPIC_API_KEY = "ambient-anthropic";
  try {
    const env = await buildRuntimeEnv({
      message: {
        ...baseMessage,
        manifest: { sandbox: { env: { APP_MODE: "prod" } } },
      },
      flue: {},
      settings: { workDir: "/tmp/flue-test", pathEnv: "/bin" },
      resolveSecrets: resolver({}),
    });

    assert.equal(env.APP_MODE, "prod");
    assert.equal(env.PATH, "/bin");
    assert.equal(env.NODE_ENV, "production");
    assert.equal(env.OPENROUTER_API_KEY, undefined);
    assert.equal(env.OPENAI_API_KEY, undefined);
    assert.equal(env.ANTHROPIC_API_KEY, undefined);
  } finally {
    delete process.env.OPENROUTER_API_KEY;
    delete process.env.OPENAI_API_KEY;
    delete process.env.ANTHROPIC_API_KEY;
  }
});

test("declared secrets are injected only when resolved", async () => {
  const env = await buildRuntimeEnv({
    message: {
      ...baseMessage,
      manifest: { sandbox: { secrets: ["GITHUB_TOKEN", "OPENAI_API_KEY"] } },
    },
    flue: {},
    settings: { workDir: "/tmp/flue-test" },
    resolveSecrets: resolver({ GITHUB_TOKEN: "ghp_secret", OPENAI_API_KEY: "declared-openai" }),
  });

  assert.equal(env.GITHUB_TOKEN, "ghp_secret");
  assert.equal(env.OPENAI_API_KEY, "declared-openai");
});

test("declared secrets fail closed when unresolved", async () => {
  await assert.rejects(
    buildRuntimeEnv({
      message: {
        ...baseMessage,
        manifest: { sandbox: { secrets: ["GITHUB_TOKEN", "MISSING_TOKEN"] } },
      },
      flue: {},
      settings: { workDir: "/tmp/flue-test" },
      resolveSecrets: resolver({ GITHUB_TOKEN: "ghp_secret" }),
    }),
    /Declared runtime secrets were not found: MISSING_TOKEN\./,
  );
});

test("routing env fails loudly when worker routing settings are incomplete", async () => {
  await assert.rejects(
    buildRuntimeEnv({
      message: baseMessage,
      flue: { routingRouterId: "rtr_123" },
      settings: { workDir: "/tmp/flue-test", routingBaseUrl: "https://routing.test" },
      resolveSecrets: resolver({}),
    }),
    /DARI_ROUTING_INTERNAL_TOKEN is not configured/,
  );
});

test("routing env uses a scoped runtime token", async () => {
  const env = await buildRuntimeEnv({
    message: baseMessage,
    flue: { routingRouterId: "rtr_123" },
    settings: {
      workDir: "/tmp/flue-test",
      routingBaseUrl: "https://routing.test/",
      routingInternalToken: "internal-secret",
      routingTokenTtlSeconds: 60,
      nowSeconds: () => 1_700_000_000,
    },
    resolveSecrets: resolver({}),
  });

  assert.equal(env.DARI_ROUTING_URL, "https://routing.test/rtr_123");
  assert.equal(env.DARI_ROUTING_BASE_URL, "https://routing.test");
  assert.equal(env.DARI_ROUTING_MODEL, "dari/routing");
  assert.notEqual(env.DARI_ROUTING_API_KEY, "internal-secret");
  assert.match(env.DARI_ROUTING_API_KEY, /^dari_runtime_/);

  const token = env.DARI_ROUTING_API_KEY.slice("dari_runtime_".length);
  const [payloadText, signature] = token.split(".");
  const expected = createHmac("sha256", "internal-secret").update(payloadText).digest("base64url");
  assert.equal(signature, expected);
  assert.deepEqual(JSON.parse(Buffer.from(payloadText, "base64url").toString("utf8")), {
    organization_id: "org_123",
    user_id: "usr_123",
    router_id: "rtr_123",
    exp: 1_700_000_060,
  });
});

test("routing env omits user identity for unattributed sessions", async () => {
  const env = await buildRuntimeEnv({
    message: { ...baseMessage, userId: null },
    flue: { routingRouterId: "rtr_123" },
    settings: {
      workDir: "/tmp/flue-test",
      routingBaseUrl: "https://routing.test",
      routingInternalToken: "internal-secret",
      routingTokenTtlSeconds: 60,
      nowSeconds: () => 1_700_000_000,
    },
    resolveSecrets: resolver({}),
  });

  const token = env.DARI_ROUTING_API_KEY.slice("dari_runtime_".length);
  const [payloadText] = token.split(".");
  assert.deepEqual(JSON.parse(Buffer.from(payloadText, "base64url").toString("utf8")), {
    organization_id: "org_123",
    router_id: "rtr_123",
    exp: 1_700_000_060,
  });
});
