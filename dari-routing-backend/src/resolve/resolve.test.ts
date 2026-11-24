import { afterAll, beforeAll, beforeEach, expect, test } from "bun:test";
import type { SQL } from "bun";
import { existsSync } from "node:fs";
import { join } from "node:path";

import { credentialCipher } from "../credentials/cipher";
import type { RoutingDb } from "../db/client";
import { newId } from "../db/ids";
import { adminSql, describeWithDatabase, seedOrganization, TEST_DATABASE_URL, writerSql } from "../db/test_support";
import { setGatewayPriceFeedsForTests } from "./catalog";
import { composeResolve, resetPublicEvalCatalogForTests, type ResolveOutcome, type ResolvePayload } from "./resolve";
import { resolveDiffs } from "./shadow";

/**
 * Resolve composed here against the control plane's own endpoint, over one
 * seeded database. Every case asserts what the control plane's tests expect;
 * where `uv` and dari-backend are present (CI's routing job has both), each
 * answer must also equal the Python endpoint's exactly.
 */

const BACKEND = join(import.meta.dir, "../../../dari-backend");
const PARITY = process.env.DARI_ROUTING_RESOLVE_PARITY !== "0" && existsSync(BACKEND) && Bun.which("uv") !== null;
const MANAGED = { openai: "sk-managed-openai", anthropic: "sk-managed-anthropic", fireworks: "fw-managed" };
// The routing service reads managed keys under DARI_MANAGED_; the control plane under the bare names.
const ENV = {
  DARI_MANAGED_OPENAI_API_KEY: MANAGED.openai,
  DARI_MANAGED_ANTHROPIC_API_KEY: MANAGED.anthropic,
  DARI_MANAGED_FIREWORKS_API_KEY: MANAGED.fireworks,
};
const PYTHON_ENV = { OPENAI_API_KEY: MANAGED.openai, ANTHROPIC_API_KEY: MANAGED.anthropic, FIREWORKS_API_KEY: MANAGED.fireworks };
const cipher = credentialCipher({ CREDENTIALS_CIPHER_BACKEND: "insecure" });
const encrypt = (plaintext: string) => Buffer.from(plaintext, "utf8").toString("base64");
const FAR = Date.now() / 1000 + 30 * 24 * 3600;

describeWithDatabase("resolve composed from Postgres", () => {
  let admin: SQL;
  let writer: SQL;
  let db: RoutingDb;
  let python: ((routerId: string, payload: ResolvePayload) => Promise<ResolveOutcome>) | null = null;
  let stopPython = () => {};

  beforeAll(async () => {
    admin = adminSql();
    writer = await writerSql();
    db = { run: (use) => use(writer), close: async () => {} };
    if (!PARITY) {
      console.warn("Resolve parity with the Python endpoint is skipped: no uv or dari-backend.");
      return;
    }
    const child = Bun.spawn(["uv", "run", "--frozen", "python", join(import.meta.dir, "python_resolve.py"), TEST_DATABASE_URL!], {
      cwd: join(BACKEND, "services/api"),
      stdin: "pipe",
      stdout: "pipe",
      stderr: "inherit",
      env: { ...process.env, ...PYTHON_ENV },
    });
    const reader = child.stdout.getReader();
    let buffered = "";
    const nextLine = async (): Promise<string> => {
      while (!buffered.includes("\n")) {
        const { value, done } = await reader.read();
        if (done) throw new Error("The Python resolve harness exited.");
        buffered += new TextDecoder().decode(value);
      }
      const index = buffered.indexOf("\n");
      const line = buffered.slice(0, index);
      buffered = buffered.slice(index + 1);
      return line;
    };
    python = async (routerId, payload) => {
      child.stdin.write(`${JSON.stringify({ router_id: routerId, payload })}\n`);
      child.stdin.flush();
      return JSON.parse(await nextLine()) as ResolveOutcome;
    };
    stopPython = () => {
      child.stdin.end();
      child.kill();
    };
  });

  afterAll(async () => {
    stopPython();
    setGatewayPriceFeedsForTests(null);
    await writer.close();
    await admin.close();
  });

  beforeEach(() => {
    // Snapshot prices on both sides, and a fresh public catalog each case.
    setGatewayPriceFeedsForTests(new Map());
    resetPublicEvalCatalogForTests();
  });

  /** Resolve here (read-only and writing) and, with parity, in Python: all three must agree. */
  const resolve = async (routerId: string, payload: ResolvePayload): Promise<ResolveOutcome> => {
    const expected = python === null ? null : await python(routerId, payload);
    resetPublicEvalCatalogForTests();
    const shadow = await composeResolve(routerId, payload, { db, cipher, fetch, env: ENV, readOnly: true });
    resetPublicEvalCatalogForTests();
    const direct = await composeResolve(routerId, payload, { db, cipher, fetch, env: ENV });
    expect(resolveDiffs(shadow, direct)).toEqual([]);
    if (expected !== null) expect(resolveDiffs(expected, direct)).toEqual([]);
    return direct;
  };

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
    models: Array<[string, string] | [string, string, { fast?: boolean; apiFallback?: boolean }]>;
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
        INSERT INTO model_router_enabled_models (router_id, model_id, row_index, provider, fast_mode, subscription_api_fallback)
        VALUES (${id}, ${model}, ${index}, ${provider}, ${options?.fast ?? false}, ${options?.apiFallback ?? false})
      `;
    }
    return id;
  };

  const binding = (routerId: string, provider: string, source: string, credentialId: string | null = null, subscription = false) => admin`
    INSERT INTO model_router_provider_credential_bindings (router_id, provider, source, credential_id, subscription)
    VALUES (${routerId}, ${provider}, ${source}, ${credentialId}, ${subscription})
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
    options: { heldUntil?: Date; modelHolds?: Record<string, { until: string; reason: string }>; token?: string } = {},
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
         updated_by_user_id, credential_kind, oauth_provider, unavailable_until, model_holds)
      VALUES (${id}, ${userId}, 'user', ${id}, ${encrypt(bundle)}, 'test-kms://local', 'fp', ${userId}, ${userId},
        'oauth', ${oauthProvider}, ${options.heldUntil?.toISOString() ?? null}::timestamptz,
        ${JSON.stringify(options.modelHolds ?? {})}::jsonb)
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
    expect(body.provider_keys).toEqual(MANAGED);
    expect(body.provider_key_sources).toEqual({ anthropic: "managed", fireworks: "managed", openai: "managed" });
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
    const routerId = await router(organizationId, userId, { models: [[GPT, "openai"], [SONNET, "amazon-bedrock"]] });
    await binding(routerId, "openai", "credential", await secret(organizationId, userId, " sk-user ", { provider: "openai" }));
    await binding(routerId, "amazon-bedrock", "credential", await secret(organizationId, userId, JSON.stringify({
      type: "aws_sigv4", access_key_id: "AKIA", secret_access_key: "s3cret", region: "us-west-2",
    }), { provider: "amazon-bedrock", authScheme: "aws_sigv4" }));
    const body = ok(await resolve(routerId, { api_key: key }));
    expect(body.provider_keys).toEqual({ openai: "sk-user" });
    expect(body.provider_auth["amazon-bedrock"]).toMatchObject({ type: "aws_sigv4", region: "us-west-2" });
    expect(body.model_configs[SONNET].api).toBe("bedrock-converse-stream");

    const azure = await router(organizationId, userId, { models: [[GPT, "azure"], [OPUS, "amazon-bedrock"]] });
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

    const gone = await router(organizationId, userId, { models: [[GPT, "openai"]] });
    await binding(gone, "openai", "credential", await secret(organizationId, userId, "sk", { provider: "openai", deleted: true }));
    expect(await resolve(gone, { api_key: key })).toEqual({
      status: 503,
      body: { detail: "Selected credential for OpenAI is unavailable." },
    });

    const meta = await router(organizationId, userId, { models: [["meta/muse-spark-1.3", "meta"]] });
    expect(await resolve(meta, { api_key: key })).toEqual({
      status: 503,
      body: { detail: "Dari-managed Meta provider key is not configured." },
    });
  });

  test("subscriptions: plans first, client-limited plans fall back, a held model moves plans, all held fails", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const key = await apiKey(organizationId, userId, { createdFor: userId });
    const routerId = await router(organizationId, userId, {
      models: [[GPT, "openai"], [OPUS, "anthropic", { apiFallback: true }], [SONNET, "anthropic"]],
    });
    await binding(routerId, "openai", "managed", null, true);
    await binding(routerId, "anthropic", "managed", null, true);
    const codex = await subscription(userId, "openai_codex", {
      modelHolds: { [GPT]: { until: new Date(Date.now() + 3600_000).toISOString(), reason: "limit" } },
    });
    const codex2 = await subscription(userId, "openai_codex");
    await subscription(userId, "anthropic_claude_code");

    // Not Claude Code: Opus falls back to the API, Sonnet (no fallback) still does as its own plan is client-limited.
    const body = ok(await resolve(routerId, { api_key: key }));
    expect(body.provider_credentials[GPT]).toMatchObject({ subscription: "openai_codex", credentialId: codex2 });
    expect(body.model_configs[GPT].provider).toBe("openai-codex");
    expect(body.provider_credentials[OPUS]).toBeUndefined();
    expect(body.enabled_models).toEqual([GPT, OPUS, SONNET]);
    const claude = ok(await resolve(routerId, { api_key: key, client_harness: "claude_code" }));
    expect(claude.provider_credentials[OPUS]).toMatchObject({ subscription: "anthropic_claude_code" });
    expect(claude.model_fallbacks[OPUS]).toEqual([expect.objectContaining({ subscription: null })]);
    expect(codex).toBeString();

    const held = await router(organizationId, userId, { models: [[GPT, "openai"]] });
    await binding(held, "openai", "managed", null, true);
    await admin`UPDATE organization_credentials SET unavailable_until = now() + interval '1 hour' WHERE owner_user_id = ${userId}`;
    expect(await resolve(held, { api_key: key })).toMatchObject({
      status: 424,
      body: { detail: { code: "personal_subscription_unavailable" } },
    });
  });

  test("a Link grant: only its plans and keys, its pins, its ZDR, and what it cannot serve", async () => {
    const { organizationId, userId } = await seedOrganization(admin);
    const codex = await subscription(userId, "openai_codex");
    const fireworksKey = await userKey(userId, "fireworks", "fw-user");
    await subscription(userId, "anthropic_claude_code");
    const grantId = await linkGrant(organizationId, userId, [codex, fireworksKey]);
    const body = ok(await resolve("default", {
      link_grant: { id: grantId, pins: null, tags: { team: "a" }, credential_ids: null },
    }));
    expect(body.link_grant_id).toBe(grantId);
    expect(body.zdr).toBe(true);
    expect(body.enabled_models).toContain(GPT);
    expect(body.enabled_models).toContain(KIMI);
    expect(body.enabled_models).not.toContain(OPUS);
    expect(body.link_key_credential_ids).toEqual({ fireworks: fireworksKey });
    expect(body.provider_keys).toEqual({ fireworks: "fw-user" });
    expect(body.link_tags).toEqual({ team: "a" });

    const pinned = ok(await resolve("default", {
      link_grant: { id: grantId, pins: [{ model: GPT, thinking: "high" }], tags: null, credential_ids: [codex] },
    }));
    expect(pinned.enabled_models).toEqual([GPT]);
    expect(pinned.link_pins).toEqual([{ model: GPT, thinking: "high" }]);

    expect((await resolve("rtr_other", { link_grant: { id: grantId, pins: null, tags: null, credential_ids: null } })).status).toBe(401);
    await admin`UPDATE organization_credentials SET unavailable_until = now() + interval '1 hour' WHERE id = ${codex}`;
    const unserved = await resolve("default", { link_grant: { id: grantId, pins: null, tags: null, credential_ids: [codex] } });
    expect(unserved).toMatchObject({ status: 424, body: { detail: { code: "link_grant_unserved", link_unserved: ["openai"] } } });
    await admin`UPDATE link_grants SET revoked_at = now() WHERE id = ${grantId}`;
    expect((await resolve("default", { link_grant: { id: grantId, pins: null, tags: null, credential_ids: null } })).status).toBe(401);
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
    const routerId = await router(organizationId, userId, { models: [["acme/coder", "acme"]], columns: { zdr: true } });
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
    expect(body.provider_keys).toEqual({ acme: "acme-key" });
    expect(body.zdr).toBe(true);
    expect(body.prefix_hits).toHaveLength(1);
    expect(body.prefix_hits[0]).toMatchObject({ hash, conversation_id: "conv-1", message_depth: 3, prompt_tokens: 12 });
  });
});
