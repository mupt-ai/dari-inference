import { buildSelectorRequest } from "@mupt-ai/dari-router/policy-engine";
import { handleAutoRouterSelect } from "../ingress/auto_router";
import { afterAll, beforeAll, beforeEach, expect, test } from "bun:test";
import type { SQL } from "bun";

import { credentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import { setGatewayPriceFeedsForTests } from "./catalog";
import { composeResolve, resetPublicEvalCatalogForTests, type ResolveOutcome, type ResolvePayload } from "./resolve";

/**
 * Resolve composed from Postgres, over one seeded database: each case asserts
 * what the request should be served.
 */

const MANAGED = { openai: "sk-managed-openai", anthropic: "sk-managed-anthropic", fireworks: "fw-managed" };
// The routing service reads managed keys under DARI_MANAGED_.
const ENV = {
  DARI_MANAGED_OPENAI_API_KEY: MANAGED.openai,
  DARI_MANAGED_ANTHROPIC_API_KEY: MANAGED.anthropic,
  DARI_MANAGED_FIREWORKS_API_KEY: MANAGED.fireworks,
  DARI_LINK_RELAY_URL: "https://relay.test",
  DARI_LINK_RELAY_SECRET: "relay-secret",
};
const cipher = credentialCipher({ CREDENTIALS_CIPHER_BACKEND: "insecure" });
const encrypt = (plaintext: string) => Buffer.from(plaintext, "utf8").toString("base64");
const FAR = Date.now() / 1000 + 30 * 24 * 3600;

describeWithDatabase("resolve composed from Postgres", () => {
  let admin: SQL;
  let writer: SQL;
  let db: RoutingDb;
  let checkouts = 0;

  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    db = {
      run: (use) => {
        checkouts += 1;
        return use(writer);
      },
      close: async () => {},
    };
  });

  afterAll(async () => {
    setGatewayPriceFeedsForTests(null);
    await writer.close();
    await admin.close();
  });

  beforeEach(() => {
    // Snapshot prices, and a fresh public catalog each case.
    setGatewayPriceFeedsForTests(new Map());
    resetPublicEvalCatalogForTests();
    checkouts = 0;
  });

  const resolve = (routerId: string, payload: ResolvePayload, env: Record<string, string> = ENV): Promise<ResolveOutcome> =>
    composeResolve(routerId, payload, { db, cipher, fetch, env });

  const ok = (outcome: ResolveOutcome): Record<string, any> => {
    if (outcome.status !== 200) throw new Error(`resolve answered ${outcome.status}: ${JSON.stringify(outcome.body)}`);
    return outcome.body as Record<string, any>;
  };

  // Seeding, as the database owner.

  const apiKey = async (
    organizationId: string,
    userId: string,
    options: { keyType?: string; createdFor?: string | null } = {},
  ): Promise<string> => {
    const plaintext = `dak_${newId("key")}`;
    const hash = new Bun.CryptoHasher("sha256").update(plaintext).digest("hex");
    await admin`
      INSERT INTO organization_api_keys
        (id, organization_id, label, key_prefix, key_hash, key_kind, key_type, created_by_user_id, created_for_user_id)
      VALUES (${newId("oak")}, ${organizationId}, 'Test', ${plaintext.slice(0, 24)}, ${hash}, 'MANUAL', ${options.keyType ?? "routing"},
        ${userId}, ${options.createdFor ?? null})
    `;
    return plaintext;
  };

  type RouterSeed = {
    models: Array<[string, string] | [string, string, { fast?: boolean; sources?: string[] }]>;
    providerNames?: string[];
    isDefault?: boolean;
    columns?: Record<string, unknown>;
  };

  const router = async (organizationId: string, userId: string, seed: RouterSeed): Promise<string> => {
    const id = newId("rtr");
    const providers = seed.providerNames ?? [...new Set(seed.models.map(([, provider]) => provider))];
    await admin`
      INSERT INTO model_routers (id, organization_id, name, is_default, provider_names, created_by_user_id)
      VALUES (${id}, ${organizationId}, 'Router', ${seed.isDefault ?? false}, ${JSON.stringify(providers)}::jsonb, ${userId})
    `;
    for (const [column, value] of Object.entries(seed.columns ?? {})) {
      const json = typeof value === "object" && value !== null;
      await admin.unsafe(
        `UPDATE model_routers SET ${column} = $1${json ? "::jsonb" : ""} WHERE id = $2`,
        [json ? JSON.stringify(value) : value, id],
      );
    }
    for (const [index, [model, provider, options]] of seed.models.entries()) {
      await admin`
        INSERT INTO model_router_enabled_models (router_id, model_id, row_index, provider, fast_mode, sources)
        VALUES (${id}, ${model}, ${index}, ${provider}, ${options?.fast ?? false},
          ${JSON.stringify(options?.sources ?? ["managed"])}::jsonb)
      `;
    }
    return id;
  };

  const binding = (routerId: string, provider: string, source: string, credentialId: string | null = null) => admin`
    INSERT INTO model_router_provider_credential_bindings (router_id, provider, source, credential_id)
    VALUES (${routerId}, ${provider}, ${source}, ${credentialId})
  `;

  const secret = async (
    organizationId: string,
    userId: string,
    value: string,
    fields: { provider?: string | null; authScheme?: string | null; deleted?: boolean } = {},
  ): Promise<string> => {
    const id = newId("ocr");
    await admin`
      INSERT INTO organization_credentials
        (id, organization_id, scope, name, ciphertext, kms_key_name, value_fingerprint, created_by_user_id,
         updated_by_user_id, credential_kind, provider, auth_scheme, deleted_at)
      VALUES (${id}, ${organizationId}, 'organization', ${`SECRET_${id}`}, ${encrypt(value)}, 'test-kms://local', 'fp',
        ${userId}, ${userId}, 'secret', ${fields.provider === undefined ? null : fields.provider},
        ${fields.authScheme ?? null}, CASE WHEN ${fields.deleted ?? false} THEN now() END)
    `;
    return id;
  };

  const subscription = async (
    userId: string,
    oauthProvider: string,
    options: { heldUntil?: Date; modelHolds?: Record<string, { until: string; reason: string }>; token?: string; label?: string } = {},
  ): Promise<string> => {
    const id = newId("ocr");
    const bundle = JSON.stringify({
      access_token: options.token ?? `tok-${id}`,
      account_id: null,
      expires_at: FAR,
      provider: oauthProvider,
      refresh_token: "refresh",
      version: 1,
    });
    await admin`
      INSERT INTO organization_credentials
        (id, owner_user_id, scope, name, ciphertext, kms_key_name, value_fingerprint, created_by_user_id,
         updated_by_user_id, credential_kind, oauth_provider, unavailable_until, model_holds, label)
      VALUES (${id}, ${userId}, 'user', ${id}, ${encrypt(bundle)}, 'test-kms://local', 'fp', ${userId}, ${userId},
        'oauth', ${oauthProvider}, ${options.heldUntil?.toISOString() ?? null}::timestamptz,
        ${JSON.stringify(options.modelHolds ?? {})}::jsonb, ${options.label ?? null})
    `;
    return id;
  };

  const userKey = async (userId: string, provider: string, value: string): Promise<string> => {
    const id = newId("ocr");
    await admin`
      INSERT INTO organization_credentials
        (id, owner_user_id, scope, name, ciphertext, kms_key_name, value_fingerprint, created_by_user_id,
         updated_by_user_id, credential_kind, provider)
      VALUES (${id}, ${userId}, 'user', ${id}, ${encrypt(value)}, 'test-kms://local', 'fp', ${userId}, ${userId},
        'secret', ${provider})
    `;
    return id;
  };

  const paidCredit = async (organizationId: string) => {
    await admin`
      INSERT INTO organization_credit_grants (id, organization_id, amount_usd, grant_kind)
      VALUES (${newId("ocg")}, ${organizationId}, 5, 'test')
    `;
    await admin`
      INSERT INTO organization_billing_subscriptions (id, organization_id, provider, provider_subscription_id, status)
      VALUES (${newId("obs")}, ${organizationId}, 'stripe', ${newId("sub")}, 'active')
    `;
  };

  const linkGrant = async (organizationId: string, userId: string, credentialIds: string[], saveHistory = false) => {
    const appId = newId("lnk");
    await admin`INSERT INTO link_apps (id, name, redirect_uris) VALUES (${appId}, 'App', '[]'::jsonb)`;
    const id = newId("lgr");
    await admin`
      INSERT INTO link_grants (id, app_id, user_id, organization_id, credential_ids, save_history)
      VALUES (${id}, ${appId}, ${userId}, ${organizationId}, ${JSON.stringify(credentialIds)}::jsonb, ${saveHistory})
    `;
    return id;
  };

  const GPT = "openai/gpt-6-astra";
  const OPUS = "anthropic/claude-opus-5";
  const SONNET = "anthropic/claude-sonnet-5";
  const KIMI = "moonshotai/Kimi-K3";

  test("a router on managed keys: configs, prices, levels, rules, roles, evals, and billing", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    await paidCredit(organizationId);
    const routerId = await router(organizationId, userId, {
      models: [[GPT, "openai", { fast: true }], [OPUS, "anthropic"], [KIMI, "fireworks"]],
      columns: {
        model_thinking_levels: { [GPT]: ["high", "LOW", "nonsense-is-not-stored"].slice(0, 2), [KIMI]: ["minimal"] },
        model_output_token_overrides: { [GPT]: { high: 4321, max: 5 }, "not/enabled": { high: 1 } },
        routing_strategy: "custom",
        custom_config_json: { rules: [{ when: " plans ", use: KIMI, thinking_level: "minimal" }], extra: true },
        role_models: { main: GPT, subagent: null },
        role_prompts: { main: "  Be brief.  ", subagent: "   " },
        primary_retries: 3,
        speculative_routing: false,
        eval_score_imputation: true,
      },
    });
    const evalId = newId("evl");
    await admin`INSERT INTO evals (id, organization_id, name, description, min_score, max_score) VALUES (${evalId}, ${organizationId}, 'Ours', NULL, 0, 100)`;
    const score = (row: number, model: string, value: number, metadata: Record<string, unknown>) => admin`
      INSERT INTO eval_scores (id, eval_id, row_index, model_id, score, notes, metadata_json)
      VALUES (${newId("evs")}, ${evalId}, ${row}, ${model}, ${value}, 'n', ${JSON.stringify(metadata)}::jsonb)
    `;
    await score(0, GPT, 70, { thinking_level: "HIGH" });
    await score(1, GPT, 71, { thinking_level: "high" });
    await score(2, KIMI, 60, { thinking_level: "low" });
    await score(3, KIMI, 61, { thinking_level: "minimal" });
    await score(4, "other/model", 50, {});
    await score(5, OPUS, 10, { public_benchmark: true, sync_status: "inactive" });

    const publicId = `evl_public_${newId("x")}`;
    await admin`INSERT INTO evals (id, organization_id, name, description, min_score, max_score) VALUES (${publicId}, NULL, 'Bench', 'Public', 0, 1)`;
    const source = { public_benchmark: true, source_id: "bench", source_name: "Bench", source_url: "https://bench.test", harness: "h" };
    for (const [row, metadata] of [
      { ...source, sync_status: "inactive" },
      { ...source, thinking_level: "high", source_row_name: "GPT (high)", sample_count: 40, cost_per_task_usd: 0.25 },
      { ...source, thinking_level: "xhigh", sample_count: 0, cost_per_task_usd: -1 },
    ].entries()) {
      await admin`
        INSERT INTO eval_scores (id, eval_id, row_index, model_id, score, notes, metadata_json)
        VALUES (${newId("evs")}, ${publicId}, ${row}, ${GPT}, ${0.5 + row / 10}, NULL, ${JSON.stringify(metadata)}::jsonb)
      `;
    }

    const body = ok(await resolve(routerId, { api_key: await apiKey(organizationId, userId) }));
    expect(body.enabled_models).toEqual([GPT, OPUS, KIMI]);
    const card = body.public_eval_catalog.find((entry: { id: string }) => entry.id === publicId);
    expect(card).toMatchObject({ source_id: "bench", harness: "h", description: "Public" });
    expect(card.scores).toHaveLength(2);
    // Managed keys travel per model, billed as managed; the router has no saved keys.
    expect(body.provider_keys).toEqual({});
    expect(body.provider_key_sources).toEqual({});
    expect(body.provider_credentials[GPT]).toEqual({ apiKey: MANAGED.openai, managed: true });
    expect(body.provider_credentials[KIMI]).toEqual({ apiKey: MANAGED.fireworks, managed: true });
    expect(body.managed_keys).toEqual({});
    expect(body.fast_models).toEqual([GPT]);
    expect(body.model_configs[GPT].fast_mode).toBe(true);
    expect(body.model_configs[GPT].average_output_tokens.high).toBe(4321);
    expect(body.model_thinking_levels[GPT]).toEqual(["low", "high"]);
    expect(body.custom_config).toEqual({ rules: [{ when: "plans", use: KIMI, thinking_level: expect.any(String) }] });
    expect(body.role_models).toEqual({ main: GPT, subagent: null });
    expect(body.role_prompts).toEqual({ main: "Be brief.", subagent: null });
    expect(body.evals[0].scores.map((row: { model_id: string }) => row.model_id)).toContain("other/model");
    expect(body.credit_exhausted).toBe(false);
    expect(body.autorouting_enabled).toBe(true);
    expect(body.primary_retries).toBe(3);
    // The pool is small: the router and its reads, its model configs, its evals and billing, the public catalog.
    expect(checkouts).toBe(4);
  });

  test("connected selection sends stored evidence to the policy even when the gateway has no cards", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const sol = "openai/gpt-6.2-sol";
    const astra = "openai/gpt-6.2-astra";
    const predecessor = "openai/gpt-5.6-sol";
    const id = await router(organizationId, userId, { models: [[sol, "openai"], [astra, "openai"]],
      columns: { eval_score_imputation: true } });
    const card = newId("evl");
    await admin`INSERT INTO evals (id, organization_id, name, min_score, max_score) VALUES (${card}, ${organizationId}, 'Coding', 0, 100)`;
    for (const [index, model] of [predecessor, astra].entries()) {
      await admin`INSERT INTO eval_scores (id, eval_id, row_index, model_id, score, metadata_json)
        VALUES (${newId("evs")}, ${card}, ${index}, ${model}, ${80 + index}, '{"thinking_level":"medium"}'::jsonb)`;
    }
    const { selectorRequest } = buildSelectorRequest({ selectorModel: "stub", messages: [{ role: "user", content: "Fix the build" }],
      candidates: [sol, astra].map(model => ({ model, reasoningEffort: "medium" })), evals: [] });
    let evidence: unknown;
    const response = await handleAutoRouterSelect(new Request(`https://routing.test/v1/gateway/routers/${id}/select`, {
      method: "POST", headers: { Authorization: "Bearer test" }, body: JSON.stringify(selectorRequest),
    }), {
      selectorModel: "stub", contextWindowChars: async () => 100_000,
      select: async args => {
        evidence = args.selectorInput.imported_evals.find(entry => entry.id === card)?.scores;
        return { ...args, outputText: "stub", decision: { selectedModel: astra, reasoningEffort: "medium", reason: "stub" }, usage: null, latencyMs: 0 };
      },
    }, async () => ({ organization_id: organizationId, autorouting_enabled: true, credit_exhausted: false }), id, () => db);
    expect(response.status).toBe(200);
    expect(evidence).toEqual(expect.arrayContaining([
      expect.objectContaining({ model_id: sol, score: 80, source_model_id: predecessor }),
      expect.objectContaining({ model_id: astra, score: 81 }),
    ]));
  });

  test("keys: the default alias takes any key type; a router takes only its own organization's routing key", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const other = await seedOrganization(admin);
    const routerId = await router(organizationId, userId, { models: [[OPUS, "anthropic"]], isDefault: true });
    const management = await apiKey(organizationId, userId, { keyType: "management" });
    const body = ok(await resolve("default", { api_key: management }));
    expect(body.router_id).toBe(routerId);
    expect(body.credit_exhausted).toBe(true);
    expect(body.autorouting_enabled).toBe(false);
    expect((await resolve(routerId, { api_key: management })).status).toBe(401);
    expect((await resolve(routerId, { api_key: await apiKey(other.organizationId, other.userId) })).status).toBe(401);
    expect((await resolve("rtr_missing", { api_key: management })).status).toBe(401);
    expect((await resolve("default", { api_key: "dak_unknown" })).status).toBe(401);
    await admin`UPDATE model_routers SET deleted_at = now() WHERE id = ${routerId}`;
    expect((await resolve(routerId, { api_key: await apiKey(organizationId, userId) })).status).toBe(401);
  });

  test("BYOK: an API key secret, AWS SigV4 for Bedrock, a deleted selection, and an unset managed key", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = await apiKey(organizationId, userId);
    const routerId = await router(organizationId, userId, {
      models: [[GPT, "openai", { sources: ["key", "managed"] }], [SONNET, "amazon-bedrock", { sources: ["key"] }]],
    });
    await binding(routerId, "openai", "credential", await secret(organizationId, userId, " sk-user ", { provider: "openai" }));
    await binding(routerId, "amazon-bedrock", "credential", await secret(organizationId, userId, JSON.stringify({
      type: "aws_sigv4", access_key_id: "AKIA", secret_access_key: "s3cret", region: "us-west-2",
    }), { provider: "amazon-bedrock", authScheme: "aws_sigv4" }));
    const body = ok(await resolve(routerId, { api_key: key }));
    expect(body.provider_keys).toEqual({ openai: "sk-user" });
    expect(body.provider_key_sources).toEqual({ "amazon-bedrock": "user", openai: "user" });
    // The saved key serves first; Dari's managed key is the fallback.
    expect(body.provider_credentials[GPT]).toBeUndefined();
    expect(body.model_fallbacks[GPT]).toEqual([expect.objectContaining({ managed: true })]);
    expect(body.managed_keys).toEqual({ openai: MANAGED.openai });
    expect(body.provider_auth["amazon-bedrock"]).toMatchObject({ type: "aws_sigv4", region: "us-west-2" });
    expect(body.model_configs[SONNET].api).toBe("bedrock-converse-stream");

    const azure = await router(organizationId, userId, {
      models: [[GPT, "azure", { sources: ["key"] }], [OPUS, "amazon-bedrock", { sources: ["key"] }]],
    });
    await binding(azure, "azure", "credential", await secret(organizationId, userId, JSON.stringify({
      type: "azure_api_key", api_key: "az-key", endpoint: "https://res.services.ai.azure.com/",
    }), { provider: "azure", authScheme: "azure_api_key" }));
    await binding(azure, "amazon-bedrock", "credential", await secret(organizationId, userId, JSON.stringify({
      type: "aws_assume_role", role_arn: "arn:aws:iam::123456789012:role/dari", external_id: organizationId, region: "us-east-1",
    }), { provider: "amazon-bedrock", authScheme: "aws_assume_role" }));
    const cloud = ok(await resolve(azure, { api_key: key }));
    expect(cloud.provider_keys).toEqual({ azure: "az-key" });
    expect(cloud.model_configs[GPT].base_url).toBe("https://res.services.ai.azure.com/openai/v1");
    expect(cloud.provider_auth["amazon-bedrock"]).toMatchObject({ type: "aws_assume_role", external_id: organizationId });

    const gone = await router(organizationId, userId, { models: [[GPT, "openai", { sources: ["key"] }]] });
    await binding(gone, "openai", "credential", await secret(organizationId, userId, "sk", { provider: "openai", deleted: true }));
    expect(await resolve(gone, { api_key: key })).toEqual({
      status: 503,
      body: { detail: "Selected credential for OpenAI is unavailable." },
    });

    // "managed" without a Dari key for the provider is skipped: nothing serves.
    const meta = await router(organizationId, userId, { models: [["meta/muse-spark-1.3", "meta"], [GPT, "openai"]] });
    expect(ok(await resolve(meta, { api_key: key })).enabled_models).toEqual([GPT]);
  });

  test("sources: in order, and no stored plan serves: hosted Dari holds no plans", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = await apiKey(organizationId, userId, { createdFor: userId });
    const routerId = await router(organizationId, userId, {
      models: [[KIMI, "vercel-token-pass", { sources: ["plan"] }], [OPUS, "anthropic", { sources: ["plan", "managed"] }],
        [SONNET, "anthropic", { sources: ["plan"] }]],
    });
    // Plans Dari stored before it stopped holding them serve nothing here.
    for (const kind of ["vercel_token_pass", "anthropic_claude_code", "openai_codex", "opencode_go"]) {
      await subscription(userId, kind);
    }

    // Opus goes to Dari's key; Kimi and Sonnet (plan only) are dropped.
    const body = ok(await resolve(routerId, { api_key: key }));
    expect(body.provider_credentials[OPUS]).toEqual({ apiKey: MANAGED.anthropic, managed: true });
    expect(body.provider_credentials[KIMI]).toBeUndefined();
    expect(body.model_fallbacks[OPUS]).toBeUndefined();
    expect(body.enabled_models).toEqual([OPUS]);
    expect(body.model_sources).toEqual({ [OPUS]: ["plan", "managed"] });
    expect(body.reset_min_hours).toBe(24);

    // Managed first: a plan would only be a fallback, and none is one.
    const apiFirstId = await router(organizationId, userId, {
      models: [[OPUS, "anthropic", { sources: ["managed", "plan"] }]],
      columns: { reset_min_hours: 6 },
    });
    const apiFirst = ok(await resolve(apiFirstId, { api_key: key }));
    expect(apiFirst.reset_min_hours).toBe(6);
    expect(apiFirst.provider_credentials[OPUS]).toEqual({ apiKey: MANAGED.anthropic, managed: true });
    expect(apiFirst.model_fallbacks[OPUS]).toBeUndefined();

    // "key" without a saved key is skipped, not an error; with no plan either,
    // nothing serves.
    const noApi = await router(organizationId, userId, {
      models: [[KIMI, "vercel-token-pass", { sources: ["key", "plan"] }], [OPUS, "anthropic", { sources: ["key"] }],
        [GPT, "openai", { sources: ["plan"] }]],
    });
    await binding(noApi, "vercel-token-pass", "subscription");
    await binding(noApi, "anthropic", "subscription");
    await binding(noApi, "openai", "subscription");
    expect(await resolve(noApi, { api_key: key })).toMatchObject({ status: 424 });
  });

  test("a Link grant: only its keys, its pins, its ZDR, and what it cannot serve", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const fireworksKey = await userKey(userId, "fireworks", "fw-user");
    // Plans granted before Link stopped offering them serve nothing.
    const pass = await subscription(userId, "vercel_token_pass");
    const claude = await subscription(userId, "anthropic_claude_code");
    const openCode = await subscription(userId, "opencode_go");
    const grantId = await linkGrant(organizationId, userId, [pass, fireworksKey, claude, openCode]);
    const body = ok(await resolve("default", {
      link_grant: { id: grantId, pins: null, tags: { team: "a" }, credential_ids: null },
    }));
    expect(body.link_grant_id).toBe(grantId);
    expect(body.model_sources[KIMI]).toEqual(["plan", "key"]);
    expect(body.zdr).toBe(true);
    expect(body.enabled_models).toContain(KIMI);
    expect(body.enabled_models).not.toContain(OPUS);
    expect(Object.values(body.provider_credentials)).toEqual([]);
    expect(body.link_granted).toEqual([]);
    expect(body.link_key_credential_ids).toEqual({ fireworks: fireworksKey });
    expect(body.provider_keys).toEqual({ fireworks: "fw-user" });
    expect(body.link_tags).toEqual({ team: "a" });

    const pinned = ok(await resolve("default", {
      link_grant: { id: grantId, pins: [{ model: KIMI, thinking: "high" }], tags: null, credential_ids: [fireworksKey] },
    }));
    expect(pinned.enabled_models).toEqual([KIMI]);
    expect(pinned.link_pins).toEqual([{ model: KIMI, thinking: "high" }]);

    expect((await resolve("rtr_other", { link_grant: { id: grantId, pins: null, tags: null, credential_ids: null } })).status).toBe(401);
    // A grant left with only plans serves nothing.
    const unserved = await resolve("default", { link_grant: { id: grantId, pins: null, tags: null, credential_ids: [pass] } });
    expect(unserved).toMatchObject({ status: 424, body: { detail: { code: "link_grant_unserved", link_unserved: [] } } });
    await admin`UPDATE link_grants SET revoked_at = now() WHERE id = ${grantId}`;
    expect((await resolve("default", { link_grant: { id: grantId, pins: null, tags: null, credential_ids: null } })).status).toBe(401);
  });

  // A computer the user paired, seen `seenSecondsAgo` ago, with one plan on it.
  const devicePlan = async (userId: string, kind: string, options: { seenSecondsAgo?: number; label?: string } = {}) => {
    const deviceId = newId("gw");
    await admin`
      INSERT INTO link_devices (id, user_id, name, connected, last_seen_at)
      VALUES (${deviceId}, ${userId}, 'Ada''s MacBook', true, now() - make_interval(secs => ${options.seenSecondsAgo ?? 5}))
    `;
    const id = newId("ldp");
    const localId = newId("local");
    await admin`
      INSERT INTO link_device_plans (id, device_id, user_id, local_id, provider, name, label)
      VALUES (${id}, ${deviceId}, ${userId}, ${localId}, ${kind}, 'PLAN', ${options.label ?? null})
    `;
    return { id, deviceId, localId };
  };

  test("a Link grant's plans on the user's computers serve through the relay first, and only while it is online", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const claude = await devicePlan(userId, "anthropic_claude_code", { label: "Work" });
    const chatgpt = await devicePlan(userId, "openai_codex");
    const openaiKey = await userKey(userId, "openai", "sk-user");
    const grantId = await linkGrant(organizationId, userId, [claude.id, chatgpt.id, openaiKey]);
    const grant = { id: grantId, pins: null, tags: null, credential_ids: null };
    const body = ok(await resolve("default", { link_grant: grant, client_headers: { "user-agent": "claude-cli/2.0", "x-dari-client-harness": "claude_code" } }));
    expect(body.provider_credentials[OPUS]).toEqual({
      apiKey: "relay-secret",
      subscription: "anthropic_claude_code",
      credentialId: claude.id,
      account: "Work",
    });
    // Anthropic's client adds /v1 itself; the computer is asked for the model by its Dari id.
    expect(body.model_configs[OPUS]).toMatchObject({
      provider: "dari",
      api: "anthropic-messages",
      base_url: `https://relay.test/internal/devices/${claude.deviceId}`,
      native_model_id: `dari/model/${OPUS}`,
      headers: { "user-agent": "claude-cli/2.0", "X-Dari-Device-Plan": claude.localId },
    });
    expect(body.model_configs[GPT]).toMatchObject({
      provider: "dari",
      api: "openai-responses",
      base_url: `https://relay.test/internal/devices/${chatgpt.deviceId}/v1`,
      headers: { "X-Dari-Device-Plan": chatgpt.localId },
    });
    expect(body.provider_credentials[GPT]).toMatchObject({ subscription: "openai_codex", credentialId: chatgpt.id });
    // The user's own key serves when the computer cannot.
    expect(body.model_fallbacks[GPT]).toEqual([expect.objectContaining({ subscription: null, config: expect.objectContaining({ provider: "openai" }) })]);

    // Not seen for longer than a ping allows: offline, and the key serves.
    await admin`UPDATE link_devices SET last_seen_at = now() - interval '2 minutes' WHERE id = ${chatgpt.deviceId}`;
    const offline = ok(await resolve("default", { link_grant: grant }));
    expect(offline.provider_credentials[GPT]).toBeUndefined();
    expect(offline.model_configs[GPT]).toMatchObject({ provider: "openai" });
    // With only the computer granted, the grant waits on it.
    const unserved = await resolve("default", { link_grant: { ...grant, credential_ids: [chatgpt.id] } });
    expect(unserved).toMatchObject({
      status: 424,
      body: { detail: { code: "link_grant_unserved", link_unserved: ["openai"], link_offline: { openai: ["Ada's MacBook"] } } },
    });

    // A Claude plan serves only Claude Code: to another client the grant has
    // no plan for Anthropic at all, not one at its limit or offline.
    const otherClient = await resolve("default", { link_grant: { ...grant, credential_ids: [claude.id] } });
    expect(otherClient).toMatchObject({
      status: 424,
      body: { detail: { code: "link_grant_unserved", link_granted: [], link_unserved: [], link_offline: {} } },
    });

    // A kind switched off for Link serves nothing from computers.
    const switchedOff = ok(await resolve("default", { link_grant: grant }, { ...ENV, DARI_LINK_DEVICE_KINDS: "openai_codex" }));
    expect(switchedOff.enabled_models).not.toContain(OPUS);
  });

  test("a custom model on its own credential, and prefix hits for the router", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const credentialId = await secret(organizationId, userId, "acme-key", { provider: null });
    await admin`
      INSERT INTO routing_model_catalog_entries
        (catalog_entry_id, id, organization_id, provider, display_name, native_model_id, base_url, credential_id, api,
         context_window, supported_thinking_levels, supports_managed_key, input_cost_per_mtok, output_cost_per_mtok)
      VALUES (${`${organizationId}:acme/coder`}, 'acme/coder', ${organizationId}, 'acme', 'Acme', 'coder-1',
        'https://llm.acme.test/v1', ${credentialId}, 'openai-completions', 128000, '["low","high"]'::jsonb, false, 1.5, 4)
    `;
    const routerId = await router(organizationId, userId, {
      models: [["acme/coder", "acme", { sources: ["key"] }]],
      columns: { zdr: true },
    });
    // Another provider's saved key does not stand in for the custom model's own.
    await binding(routerId, "openai", "credential", await secret(organizationId, userId, "sk-openai", { provider: "openai" }));
    const hash = new Bun.CryptoHasher("sha256").update(routerId).digest("hex");
    await admin`
      INSERT INTO routing_prefix_entries
        (prefix_hash, router_id, conversation_id, model, message_depth, input_tokens, cache_read_tokens,
         cache_write_tokens, prompt_tokens, tool_choice_fp, response_format_fp, next_model, next_reasoning_effort, updated_at)
      VALUES (${hash}, ${routerId}, 'conv-1', 'acme/coder', 3, 10, 2, 1, 12, 't', 'r', 'acme/coder', 'high',
        now() - interval '1 minute' + interval '123 microseconds')
    `;
    const body = ok(await resolve(routerId, {
      api_key: await apiKey(organizationId, userId),
      prefix_hashes: [hash, "b".repeat(64)],
      conversation_id: "conv-1",
      include_public_eval_catalog: true,
    }));
    expect(body.enabled_models).toEqual(["acme/coder"]);
    expect(body.provider_keys).toEqual({ acme: "acme-key" });
    expect(body.zdr).toBe(true);
    expect(body.prefix_hits).toHaveLength(1);
    expect(body.prefix_hits[0]).toMatchObject({ hash, conversation_id: "conv-1", message_depth: 3, prompt_tokens: 12 });
  });
});
