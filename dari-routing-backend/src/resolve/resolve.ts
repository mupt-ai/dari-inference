import type { SQL } from "bun";
import type { SubscriptionOAuthProvider } from "@mupt-ai/dari-gateway/providers/subscription_limits";
import { modelSubscriptions, subscriptionClient, subscriptionModelProvider as kindProvider } from "@mupt-ai/dari-gateway/models/subscriptions";
import { CLIENT_HARNESS_HEADER } from "@mupt-ai/dari-gateway/ingress/client_harness";
import { HOSTED_DARI_PROVIDER } from "@mupt-ai/dari-gateway/platform/routing_contract";
import { explicitModelSlug } from "@mupt-ai/dari-gateway/protocol/input/router_model";
import { providerForModel } from "@mupt-ai/dari-router/policy-engine";
import type { SubscriptionKind } from "@mupt-ai/dari-gateway/types";

import { authenticateApiKey } from "../auth/api_keys";
import type { CredentialCipher } from "../credentials/cipher";
import { candidatesFor, DEFAULT_RESET_MIN_HOURS, type Source } from "@mupt-ai/dari-gateway/models/sources";
import type { RoutingDb } from "../db/client";
import { deviceBaseUrl, linkDeviceKinds, linkRelay, type LinkRelay } from "../relay/client";
import { grantedDevicePlans, type GrantedDevicePlan } from "../store/link_devices";
import { autoroutingAllowed, creditExhausted } from "../store/billing";
import {
  activeModelHolds,
  storedCredential,
  subscriptionAccess,
  subscriptionAccount,
  touchLastUsed,
  userPlanToServe,
  type SubscriptionAccessDeps,
  type SubscriptionRow,
} from "../store/subscriptions";
import {
  builtInCatalogEntries,
  builtInOfferings,
  GATEWAYS,
  modelOfferingExecutionConfigs,
  normalizeRouterModelThinkingLevel,
  providerLabel,
  REASONING_EFFORT_VALUES,
  routerModelExecutionConfigs,
  thinkingLevelAliasRank,
  withLiveGatewayPrices,
  type ExecutionConfig,
  type ModelCost,
} from "./catalog";
import {
  AWS_AUTH_SCHEMES,
  AZURE_API_KEY_SCHEME,
  azureCredential,
  credentialsForProviders,
  customProviderCredentialIds,
  modelConfigsForCredentials,
  organizationProviderCredential,
  parseAwsAssumeRole,
  parseAwsSigV4,
  providerAuth,
  providerKeys,
  managedProviderKey,
  providerKeySources,
  ResolveConfigError,
  stored,
  validateCredentialProvider,
  type StoredCredential,
} from "./credentials";
import {
  defaultRouter,
  evalScores,
  liveRouter,
  modelSettings,
  organizationEvals,
  organizationSecret,
  parsedJson,
  prefixEntries,
  publicEvals,
  routerBindings,
  touchCredential,
  usableLinkGrant,
  userLinkPlans,
  type BindingRow,
  type EvalScoreRow,
  type LinkGrantRow,
  type LinkPlanRow,
  type ModelSettingRow,
  type PublicEvalRow,
  type RouterRow,
  type SecretRow,
} from "../store/resolve_reads";

/**
 * Router resolve, composed from Postgres: what a router or Dari Link grant
 * serves this request, answered as a status and a JSON body for the hosted
 * platform.
 *
 * No pooled connection is held across a KMS decrypt, a token refresh, or a
 * gateway price fetch. Reads with none of those between them share one short
 * `db.run`: the pool is small and each checkout queues behind every request.
 */

export const DEFAULT_ROUTER_ALIAS = "default";
const ROUTER_PRIMARY_RETRIES_DEFAULT = 1;
// Names the plan on the user's computer a relayed call is served on.
const DEVICE_PLAN_HEADER = "X-Dari-Device-Plan";
const PREFIX_HASHES_MAX = 200;

/** The resolve request, as the hosted platform builds it. */
export type ResolvePayload = {
  api_key?: string;
  link_grant?: {
    id: string;
    pins: ReadonlyArray<{ model: string; thinking: string | null }> | null;
    tags: Record<string, string> | null;
    credential_ids: string[] | null;
  };
  // The client's identifying headers, which a plan on the user's computer
  // that serves only its own client checks.
  client_headers?: Record<string, string>;
  prefix_hashes?: string[];
  conversation_id?: string;
  include_public_eval_catalog?: boolean;
};

/** What resolve answers: a status and its JSON body. */
export type ResolveOutcome = { status: number; body: unknown };

export type ResolveDeps = {
  db: RoutingDb;
  cipher: CredentialCipher;
  fetch: SubscriptionAccessDeps["fetch"];
  env: Record<string, string | undefined>;
};

// Plan providers, each with its subscription, in failover order. Hosted Dari
// holds no subscription plans: every plan connects only on the user's
// computer, so none serves here.
const SUBSCRIPTION_OAUTH_PROVIDERS: ReadonlyArray<[string, SubscriptionOAuthProvider]> = [];
const OAUTH_BY_PROVIDER = new Map(SUBSCRIPTION_OAUTH_PROVIDERS);
const PROVIDER_BY_OAUTH = new Map(SUBSCRIPTION_OAUTH_PROVIDERS.map(([provider, oauth]) => [oauth as string, provider]));
const PLAN_PROVIDERS = SUBSCRIPTION_OAUTH_PROVIDERS.map(([provider]) => provider);

type Candidate = [ExecutionConfig, StoredCredential | null];

/** `PersonalSubscriptionUnavailableError` and its Link grant form: a 424. */
class SubscriptionUnavailable extends Error {
  constructor(readonly code: string, message: string, readonly link: Record<string, unknown> = {}) {
    super(message);
  }
}

/** A chosen credential that is missing: a 503. */
class CredentialNotFound extends Error {}

/** A token refresh the provider refused: a 503. */
class RefreshFailed extends Error {}

export async function composeResolve(routerId: string, payload: ResolvePayload, deps: ResolveDeps): Promise<ResolveOutcome> {
  let resolved: Resolved | null;
  try {
    resolved = await resolvePrincipal(routerId, payload, deps);
  } catch (error) {
    if (error instanceof SubscriptionUnavailable) {
      return { status: 424, body: { detail: { code: error.code, message: error.message, ...error.link } } };
    }
    if (error instanceof ResolveConfigError || error instanceof CredentialNotFound || error instanceof RefreshFailed) {
      return { status: 503, body: { detail: error.message } };
    }
    throw error;
  }
  if (resolved === null) return { status: 401, body: { detail: "Missing or invalid router/API key." } };
  const router = resolved;
  const catalogWanted = payload.include_public_eval_catalog === true
    || (router.eval_score_imputation && router.evals.length > 0);
  const publicCatalog = catalogWanted ? await publicEvalCatalog(deps.db, router.ownConfigs) : null;
  const { ownConfigs: _, ...body } = router;
  return {
    status: 200,
    body: { ...body, ...(publicCatalog === null ? {} : { public_eval_catalog: publicCatalog }) },
  };
}

type Resolved = Record<string, unknown> & {
  organization_id: string;
  eval_score_imputation: boolean;
  evals: unknown[];
  /** The model's own configs, which the public eval catalog normalizes against. */
  ownConfigs: Record<string, ExecutionConfig>;
};

type LinkGrant = {
  id: string;
  user_id: string;
  organization_id: string;
  credential_ids: Set<string>;
  save_history: boolean;
  pins: Array<[string, string | null]> | null;
  tags: Record<string, string> | null;
};

async function resolvePrincipal(routerId: string, payload: ResolvePayload, deps: ResolveDeps): Promise<Resolved | null> {
  const common = {
    clientHeaders: payload.client_headers ?? {},
    prefixHashes: payload.prefix_hashes ?? null,
    conversationId: payload.conversation_id ?? null,
  };
  if (payload.api_key !== undefined) {
    const apiKey = payload.api_key;
    const found = await deps.db.run(async (sql) => {
      const keyed = await apiKeyRouter(sql, routerId, apiKey);
      return keyed === null ? null : { ...keyed, reads: await routeReads(sql, keyed.router, null) };
    });
    if (found === null) return null;
    return await resolvedRouter(deps, found.router, {
      ...common,
      apiKeyId: found.auth.apiKeyId,
      attributedUserId: found.auth.credentialUserId,
      credentialUserId: found.auth.credentialUserId,
      grant: null,
    }, found.reads);
  }
  const requested = payload.link_grant;
  if (requested === undefined || routerId !== DEFAULT_ROUTER_ALIAS) return null;
  const found = await deps.db.run(async (sql) => {
    const row = await usableLinkGrant(sql, requested.id);
    if (row === null) return null;
    const grant = linkGrant(row, requested);
    return { grant, reads: await routeReads(sql, linkRoute(grant), grant) };
  });
  if (found === null) return null;
  const grant = found.grant;
  return await resolvedRouter(deps, linkRoute(grant), {
    ...common,
    apiKeyId: null,
    attributedUserId: grant.user_id,
    credentialUserId: grant.user_id,
    grant,
  }, found.reads);
}

/** The router an API key may route on, and the key's authentication; null when either is refused. */
async function apiKeyRouter(sql: SQL, routerId: string, apiKey: string) {
  if (routerId === DEFAULT_ROUTER_ALIAS) {
    const auth = await authenticateApiKey(sql, apiKey, { requiredKeyType: null });
    if (auth === null) return null;
    const router = await defaultRouter(sql, auth.organizationId);
    return router === null ? null : { router, auth };
  }
  const router = await liveRouter(sql, routerId);
  if (router === null) return null;
  const auth = await authenticateApiKey(sql, apiKey, {
    requiredKeyType: "routing",
    organizationId: router.organization_id,
  });
  return auth === null ? null : { router, auth };
}

function linkGrant(row: LinkGrantRow, requested: NonNullable<ResolvePayload["link_grant"]>): LinkGrant {
  const grantIds = new Set(row.credential_ids);
  return {
    id: row.id,
    user_id: row.user_id,
    organization_id: row.organization_id,
    credential_ids: requested.credential_ids === null
      ? grantIds
      : new Set(requested.credential_ids.filter((id) => grantIds.has(id))),
    save_history: row.save_history,
    pins: requested.pins === null ? null : requested.pins.map((pin) => [pin.model, pin.thinking]),
    tags: requested.tags,
  };
}

/** What resolve reads about a route before opening any credential. */
type RouteReads = {
  bindings: BindingRow[];
  settings: ModelSettingRow[];
  linkPlans: LinkPlanRow[];
  devicePlans: GrantedDevicePlan[];
};

async function routeReads(sql: SQL, router: RouterRow, grant: LinkGrant | null): Promise<RouteReads> {
  return {
    // A Dari Link grant is served by its subscriptions and API keys alone.
    bindings: grant === null ? await routerBindings(sql, router.id) : [],
    settings: await modelSettings(sql, router.id),
    linkPlans: grant === null ? [] : await userLinkPlans(sql, grant.user_id),
    devicePlans: grant === null ? [] : await grantedDevicePlans(sql, grant.user_id, [...grant.credential_ids]),
  };
}

/** What a Dari Link grant routes on: a fresh router's settings under the grant's id. */
function linkRoute(grant: LinkGrant): RouterRow {
  return {
    id: grant.id,
    organization_id: grant.organization_id,
    provider_names: [],
    routing_strategy: "dari",
    custom_config_json: null,
    role_models: null,
    role_prompts: null,
    model_thinking_levels: null,
    model_output_token_overrides: null,
    speculative_routing: true,
    session_pinning: false,
    native_compaction: false,
    primary_retries: ROUTER_PRIMARY_RETRIES_DEFAULT,
    eval_score_imputation: true,
    image_capability_filtering: true,
    allow_long_context: false,
    lease_context_enabled: true,
    selector_image_input_enabled: true,
    zdr: false,
    reset_min_hours: DEFAULT_RESET_MIN_HOURS,
  };
}

type Principal = {
  clientHeaders: Record<string, string>;
  prefixHashes: string[] | null;
  conversationId: string | null;
  apiKeyId: string | null;
  attributedUserId: string | null;
  credentialUserId: string | null;
  grant: LinkGrant | null;
};

type PlanResolution = { credential: StoredCredential | null; heldModels: Set<string>; resetsAt?: number };


async function resolvedRouter(
  deps: ResolveDeps,
  router: RouterRow,
  principal: Principal,
  reads: RouteReads,
): Promise<Resolved> {
  const { db, cipher } = deps;
  const grant = principal.grant;

  let credentials = grant !== null ? new Map<string, StoredCredential>() : await routerCredentials(deps, reads.bindings);
  const settings = reads.settings;
  let enabledModels = settings.map((row) => row.model_id);
  let modelProviders: Record<string, string> = Object.fromEntries(settings.map((row) => [row.model_id, row.provider]));
  // A grant's plans serve nothing here: only its API keys do.
  const granted: LinkPlanRow[] = [];
  let grantedKeys: LinkPlanRow[] = [];
  // The grant's plans on the user's computers, of the kinds served from them,
  // that serve this client: a Claude Code or Muse Code plan serves only its
  // own, and to any other is no plan of the grant's at all.
  let devicePlans: GrantedDevicePlan[] = [];
  const deviceServes = (model: string, plan: GrantedDevicePlan) =>
    modelSubscriptions(model).includes(plan.provider as SubscriptionKind);
  const client = principal.clientHeaders[CLIENT_HARNESS_HEADER];
  const servesClient = (plan: GrantedDevicePlan) => {
    const only = subscriptionClient(plan.provider as SubscriptionKind);
    return only === undefined || only === client;
  };
  if (grant !== null) {
    const deviceKinds = new Set<string>(linkDeviceKinds(deps.env));
    devicePlans = reads.devicePlans.filter((plan) => deviceKinds.has(plan.provider) && servesClient(plan));
    const plans = reads.linkPlans.filter((record) => grant.credential_ids.has(record.id));
    grantedKeys = plans.filter((record) => record.credential_kind !== "oauth");
    const planProviders = new Set(granted.map(subscriptionModelProvider));
    const served = new Set([...planProviders, ...grantedKeys.map((record) => record.provider ?? "")]);
    const planModels = new Set<string>();
    const gatewayProviders = new Map<string, string>();
    for (const entry of builtInOfferings()) {
      if (planProviders.has(entry.provider)) planModels.add(entry.id);
      else if (GATEWAYS.has(entry.provider) && served.has(entry.provider) && !gatewayProviders.has(entry.id)) {
        gatewayProviders.set(entry.id, entry.provider);
      }
    }
    const catalogProviders = new Map<string, string>();
    for (const entry of builtInCatalogEntries()) {
      if (served.has(entry.provider) || planModels.has(entry.id) || devicePlans.some((plan) => deviceServes(entry.id, plan))) {
        catalogProviders.set(entry.id, entry.provider);
      }
    }
    enabledModels = [...new Set([...enabledModels, ...catalogProviders.keys(), ...gatewayProviders.keys()])];
    if (grant.pins !== null) {
      const pinned = new Set(grant.pins.map(([model]) => model));
      enabledModels = enabledModels.filter((model) => pinned.has(model));
    }
    const own = modelProviders;
    modelProviders = Object.fromEntries(enabledModels.map((model) => {
      const ownProvider = own[model];
      if (ownProvider !== undefined && served.has(ownProvider)) return [model, ownProvider];
      const catalog = catalogProviders.get(model);
      const fallbacks = [catalog !== undefined && served.has(catalog) ? catalog : undefined, gatewayProviders.get(model), catalog];
      return [model, fallbacks.find((provider) => provider !== undefined) ?? ownProvider ?? ""];
    }));
  }
  const storedFastModels = settings.filter((row) => row.fast_mode).map((row) => row.model_id);
  let modelConfigs = await withLiveGatewayPrices(await db.run((sql) =>
    routerModelExecutionConfigs(sql, enabledModels, { organizationId: router.organization_id, modelProviders })));
  let routableModels = enabledModels.filter((model) => model in modelConfigs);
  const sourcesFor = new Map(settings.map((row) => [row.model_id, row.sources]));
  const grantedKinds = new Set(granted.map((record) => record.oauth_provider));
  const grantedKeyProviders = new Set(grantedKeys.map((record) => record.provider ?? ""));
  const planOfferings = modelOfferingExecutionConfigs(routableModels, PLAN_PROVIDERS);
  const plans = new Map<string, PlanResolution>();
  const resets = new Map<string, number>();
  const heldBy = new Map<string, string>();
  const grantCredentialIds = grant?.credential_ids ?? null;
  // The relay, read only when a computer serves.
  let relay: LinkRelay | undefined;
  // The first granted plan on an online computer that serves the model now.
  const deviceFor = (model: string) =>
    devicePlans.find((plan) => plan.online && plan.unavailableUntil === null && deviceServes(model, plan));

  const planFor = async (planProvider: string, model: string): Promise<StoredCredential | null> => {
    const oauth = OAUTH_BY_PROVIDER.get(planProvider)!;
    let resolution = plans.get(planProvider);
    if (resolution === undefined) {
      resolution = await userPlan(deps, principal.credentialUserId, oauth, grantCredentialIds);
      plans.set(planProvider, resolution);
    }
    if (resolution.resetsAt !== undefined) resets.set(model, Math.min(resets.get(model) ?? Infinity, resolution.resetsAt));
    if (resolution.credential === null) return null;
    if (!resolution.heldModels.has(model)) return resolution.credential;
    const alternate = await userPlan(deps, principal.credentialUserId, oauth, grantCredentialIds, model);
    if (alternate.resetsAt !== undefined) resets.set(model, Math.min(resets.get(model) ?? Infinity, alternate.resetsAt));
    if (alternate.credential === null && !heldBy.has(model)) heldBy.set(model, oauth);
    return alternate.credential;
  };

  const candidates = new Map<string, Candidate[]>();
  const modelSources = new Map<string, Source[]>();
  for (const model of routableModels) {
    const config = modelConfigs[model]!;
    let offered = planOfferings.get(model) ?? new Map<string, ExecutionConfig>();
    if (grant !== null) {
      offered = new Map([...offered].filter(([planProvider]) => grantedKinds.has(OAUTH_BY_PROVIDER.get(planProvider)!)));
    }
    // A Link grant serves its plans, then its keys; a router model its own sources.
    let sources: Source[] = sourcesFor.get(model) ?? [];
    // A grant's keys are the user's own: "key".
    // A custom model's key is its own catalog credential, no binding needed.
    let hasKey = credentials.has(config.provider) || config.credential_id !== null;
    if (grant !== null) {
      sources = ["plan", "key"];
      hasKey = grantedKeyProviders.has(config.provider);
    }
    modelSources.set(model, sources);
    const planOptions = [...offered].map(([planProvider, planConfig]) => ({
      servesClient: true,
      candidate: async (): Promise<Candidate | null> => {
        const credential = await planFor(planProvider, model);
        if (credential === null) return null;
        return [planConfig, credential];
      },
    }));
    // A plan on the user's computer serves first: the computer serves it
    // through the relay with its own token.
    const devicePlan = deviceFor(model);
    if (devicePlan !== undefined) {
      relay ??= linkRelay(deps.env);
      planOptions.unshift({
        servesClient: true,
        candidate: async () => deviceCandidate(relay!, model, config, devicePlan, principal.clientHeaders),
      });
    }
    const modelCandidates = await candidatesFor(sources, planOptions, {
      // The router's saved key: its credential travels per provider.
      key: async (): Promise<Candidate | null> => {
        if (!hasKey) return null;
        return [config, null];
      },
      // Dari's managed key, billed to the organization's credits.
      managed: async (): Promise<Candidate | null> => {
        const managedKey = config.supports_managed_key ? managedProviderKey(config.provider, deps.env) : null;
        if (managedKey === null) return null;
        return [config, stored("managed", { key: managedKey })];
      },
    });
    if (modelCandidates.length > 0) candidates.set(model, modelCandidates);
  }

  let linkFacts: Record<string, unknown> = {};
  if (grant !== null) {
    // What the grant cannot serve now, for the gateway to word.
    const wantedProviders = new Set(routableModels.flatMap((model) => [...(planOfferings.get(model)?.keys() ?? [])]));
    // A provider whose granted computer plans serve a model nothing could serve.
    const deviceUnserved = new Set(devicePlans.flatMap((plan) =>
      routableModels.some((model) => !candidates.has(model) && deviceServes(model, plan)) ? [kindProvider(plan.provider as SubscriptionKind)] : []));
    const online = devicePlans.filter((plan) => plan.online);
    linkFacts = {
      link_granted: [
        ...granted.map((record) => ({ kind: record.oauth_provider, unavailable_until: record.unavailable_until })),
        ...online.map((plan) => ({ kind: plan.provider, unavailable_until: plan.unavailableUntil })),
      ],
      link_unserved: [...new Set([
        ...[...new Set(granted.map(subscriptionModelProvider))]
          .filter((provider) => wantedProviders.has(provider) && (plans.get(provider)?.credential ?? null) === null),
        ...deviceUnserved,
      ])].sort(),
      // Providers whose granted plans are all on computers that are offline, with those computers.
      link_offline: Object.fromEntries([...deviceUnserved].flatMap((provider) => {
        const ofProvider = devicePlans.filter((plan) => kindProvider(plan.provider as SubscriptionKind) === provider);
        return ofProvider.some((plan) => plan.online) ? [] : [[provider, [...new Set(ofProvider.map((plan) => plan.deviceName))]]];
      })),
      link_held: Object.fromEntries(
        [...heldBy.keys()].sort().filter((model) => !candidates.has(model)).map((model) => [model, heldBy.get(model)!]),
      ),
    };
  }
  const heldModels = [...resets.keys()].filter(model => !candidates.has(model));
  const levels = normalizeThinkingLevels(heldModels, modelConfigs, router.model_thinking_levels);
  const subscriptionLimits = Object.fromEntries(heldModels.map(model => [model, { levels: levels[model], resetsAt: resets.get(model)! }]));
  const dropped = candidates.size !== routableModels.length;
  routableModels = routableModels.filter((model) => candidates.has(model));
  if (grant !== null && routableModels.length === 0) {
    throw new SubscriptionUnavailable("link_grant_unserved", "This Dari Link grant serves nothing now.", linkFacts);
  }
  if (!routableModels.length && heldModels.length) {
    throw new SubscriptionUnavailable("personal_subscription_unavailable", `All subscriptions that can serve this request are at their usage limits. Retry at ${new Date(Math.min(...resets.values())).toISOString()}.`);
  }
  if (dropped && routableModels.length === 0) {
    throw new SubscriptionUnavailable(
      "personal_subscription_unavailable",
      "Your subscription can't serve any model on this router right now, "
        + "and none falls back to an API key. Mark it available early or "
        + "reconnect it at https://app.dari.dev/credentials, or let a model "
        + "on the router use your API key or Dari credits.",
    );
  }
  // Dropped models must not reach custom rules, prices, or prefix hits.
  modelConfigs = Object.fromEntries(routableModels.map((model) => [model, modelConfigs[model]!]));
  const apiProviders = new Set<string>();
  for (const model of routableModels) {
    for (const [config, credential] of candidates.get(model)!) if (credential === null) apiProviders.add(config.provider);
  }
  // A granted API key serves its provider after the granted plans.
  const linkKeyCredentialIds: Record<string, string> = {};
  for (const record of grantedKeys) {
    const provider = record.provider ?? "";
    if (apiProviders.has(provider) && !credentials.has(provider)) {
      linkKeyCredentialIds[provider] = record.id;
      credentials.set(provider, stored("user", { key: (await cipher.decrypt(record.ciphertext, record.kms_key_name)).trim() }));
    }
  }
  const customCredentials = grant !== null
    ? new Map<string, StoredCredential>()
    : await customProviderCredentials(deps, router.organization_id, modelConfigs);
  credentials = new Map([...credentials, ...customCredentials]);
  // Only the router's API credentials: every plan travels per model.
  let active = credentialsForProviders(credentials, apiProviders);
  active = await referencedCredentials(deps, router.organization_id, active, new Set(customCredentials.keys()));
  const modelThinkingLevels = normalizeThinkingLevels(routableModels, modelConfigs, router.model_thinking_levels);
  const apiModelConfigs = modelConfigsForCredentials(modelConfigs, active);
  const executionCandidates = new Map(routableModels.map((model) => [
    model,
    candidates.get(model)!.map(([config, credential]): Candidate => [
      credential === null ? apiModelConfigs[model]! : config,
      credential,
    ]),
  ]));
  const runtimeConfigs = Object.fromEntries([...executionCandidates].map(([model, list]) => [model, list[0]![0]]));
  const fastModels = normalizeFastModels(routableModels, runtimeConfigs, storedFastModels);
  const fastSet = new Set(fastModels);
  const outputOverrides = normalizeOutputTokenOverrides(routableModels, modelThinkingLevels, router.model_output_token_overrides);
  const resolvedConfig = (model: string, config: ExecutionConfig): ExecutionConfig => ({
    ...config,
    fast_mode: fastSet.has(model) && config.supports_fast_mode,
    average_output_tokens: mergedAverageOutputTokens(config.average_output_tokens, outputOverrides[model]),
  });

  const providerCredentials: Record<string, Record<string, string | boolean | null>> = {};
  const modelFallbacks: Record<string, unknown[]> = {};
  const managedKeys: Record<string, string> = {};
  for (const [model, list] of executionCandidates) {
    const first = list[0]![1];
    if (first !== null && first.source === "managed") {
      providerCredentials[model] = { apiKey: first.key, managed: true };
    } else if (first !== null) {
      providerCredentials[model] = {
        apiKey: first.key,
        subscription: first.oauth_provider,
        credentialId: first.subscription_credential_id,
        ...(first.subscription_account === null ? {} : { account: first.subscription_account }),
      };
    }
    if (list.length > 1) {
      modelFallbacks[model] = list.slice(1).map(([config, credential]) => {
        const body = modelConfigBody(resolvedConfig(model, config));
        if (credential !== null && credential.source === "managed") {
          managedKeys[config.provider] = credential.key!;
          return { config: body, managed: true };
        }
        return { config: body, subscription: credential === null ? null : credential.oauth_provider };
      });
    }
  }
  const { evals, prefixHits, exhausted, autorouting } = await db.run(async (sql) => ({
    evals: await resolvedEvals(sql, router.organization_id, routableModels, modelConfigs, router.eval_score_imputation),
    prefixHits: await freshPrefixHits(sql, router.id, principal, modelConfigs),
    exhausted: await creditExhausted(sql, router.organization_id),
    autorouting: await autoroutingAllowed(sql, router.organization_id),
  }));
  return {
    router_id: router.id,
    organization_id: router.organization_id,
    api_key_id: principal.apiKeyId,
    attributed_user_id: principal.attributedUserId,
    enabled_models: routableModels,
    subscription_limits: grant === null ? subscriptionLimits : undefined,
    provider_keys: providerKeys(active),
    provider_auth: providerAuth(active),
    provider_key_sources: providerKeySources(active),
    provider_credentials: providerCredentials,
    model_fallbacks: modelFallbacks,
    managed_keys: managedKeys,
    model_sources: Object.fromEntries(routableModels.map((model) => [model, modelSources.get(model) ?? []])),
    reset_min_hours: router.reset_min_hours,
    link_grant_id: grant?.id ?? null,
    link_models: grant !== null ? routableModels : null,
    link_key_credential_ids: grant !== null ? linkKeyCredentialIds : null,
    link_granted: linkFacts.link_granted ?? null,
    link_unserved: linkFacts.link_unserved ?? null,
    link_held: linkFacts.link_held ?? null,
    link_offline: linkFacts.link_offline ?? null,
    link_pins: grant?.pins ? grant.pins.map(([model, thinking]) => ({ model, thinking })) : null,
    link_tags: grant !== null ? grant.tags : null,
    // A grant that does not save history keeps no request content.
    zdr: router.zdr || (grant !== null && !grant.save_history),
    speculative_routing: router.speculative_routing,
    session_pinning: router.session_pinning,
    native_compaction: router.native_compaction,
    primary_retries: router.primary_retries,
    evals,
    eval_score_imputation: router.eval_score_imputation,
    image_capability_filtering: router.image_capability_filtering,
    allow_long_context: router.allow_long_context,
    lease_context_enabled: router.lease_context_enabled,
    selector_image_input_enabled: router.selector_image_input_enabled,
    prefix_hits: prefixHits,
    routing_strategy: router.routing_strategy,
    custom_config: storedCustomConfig(router.custom_config_json, modelConfigs),
    // A grant's request is served the model it named, never a role's.
    role_models: grant === null ? roleModels(router.role_models) : { main: null, subagent: null },
    role_prompts: grant === null ? rolePrompts(router.role_prompts) : { main: null, subagent: null },
    model_thinking_levels: modelThinkingLevels,
    fast_models: fastModels,
    model_prices: Object.fromEntries(Object.entries(modelConfigs).map(([model, config]) => [
      model,
      costBody(fastSet.has(model) && config.fast_mode_cost !== null ? config.fast_mode_cost : config.cost),
    ])),
    model_configs: Object.fromEntries(Object.entries(runtimeConfigs).map(([model, config]) => [
      model,
      modelConfigBody(resolvedConfig(model, config)),
    ])),
    credit_exhausted: exhausted,
    autorouting_enabled: autorouting,
    ownConfigs: modelConfigs,
  };
}

/**
 * A plan on the user's computer, served by the computer's own gateway through
 * the relay: the model asked for by its Dari id, on the protocol hosted Dari
 * itself is reached on, as a connected gateway reaches it.
 */
function deviceCandidate(
  relay: LinkRelay,
  model: string,
  config: ExecutionConfig,
  plan: GrantedDevicePlan,
  clientHeaders: Record<string, string>,
): Candidate {
  const base = deviceBaseUrl(relay, plan.deviceId);
  // Anthropic's client adds /v1 itself.
  const anthropic = providerForModel(model) === "anthropic";
  return [
    {
      ...config,
      provider: HOSTED_DARI_PROVIDER,
      native_model_id: explicitModelSlug(model),
      api: anthropic ? "anthropic-messages" : "openai-responses",
      base_url: anthropic ? base : `${base}/v1`,
      headers: { ...clientHeaders, [DEVICE_PLAN_HEADER]: plan.localId },
      credential_id: null,
      supports_managed_key: false,
      supports_fast_mode: false,
      fast_mode_cost: null,
    },
    stored("subscription", {
      key: relay.secret,
      oauth_provider: plan.provider,
      subscription_credential_id: plan.id,
      subscription_account: plan.label ?? plan.accountEmail ?? plan.deviceName,
    }),
  ];
}

function subscriptionModelProvider(record: { oauth_provider: string | null }): string {
  return PROVIDER_BY_OAUTH.get(record.oauth_provider ?? "") ?? "";
}

/** The router's saved keys: its `credential` bindings (other bindings are not keys). */
async function routerCredentials(deps: ResolveDeps, bindings: BindingRow[]): Promise<Map<string, StoredCredential>> {
  const credentials = new Map<string, StoredCredential>();
  for (const binding of bindings) {
    if (binding.source !== "credential") continue;
    if (binding.credential === null || binding.credential.deleted) {
      throw new ResolveConfigError(`Selected credential for ${providerLabel(binding.provider)} is unavailable.`);
    }
    credentials.set(binding.provider, await storedProviderCredential(deps, binding.credential));
  }
  return credentials;
}

async function storedProviderCredential(deps: ResolveDeps, record: SecretRow): Promise<StoredCredential> {
  if (record.credential_kind !== "secret") {
    throw new ResolveConfigError(`Credential ${record.name} is not a provider secret.`);
  }
  if (!AWS_AUTH_SCHEMES.has(record.auth_scheme ?? "") && record.auth_scheme !== AZURE_API_KEY_SCHEME) {
    return stored("user", { credential_id: record.id });
  }
  const plaintext = await deps.cipher.decrypt(record.ciphertext, record.kms_key_name);
  if (record.auth_scheme === AZURE_API_KEY_SCHEME) return azureCredential(plaintext, record.id);
  if (record.auth_scheme === "aws_assume_role") {
    return stored("user", { credential_id: record.id, aws_assume_role: parseAwsAssumeRole(plaintext) });
  }
  return stored("user", { credential_id: record.id, aws_sigv4: parseAwsSigV4(plaintext) });
}

/** An organization secret, decrypted, its use stamped. */
async function organizationCredentialValue(
  deps: ResolveDeps,
  organizationId: string,
  credentialId: string,
): Promise<SecretRow & { value: string }> {
  const record = await deps.db.run((sql) => organizationSecret(sql, organizationId, credentialId));
  if (record === null) throw new CredentialNotFound("Selected credential is unavailable for this organization.");
  const value = await deps.cipher.decrypt(record.ciphertext, record.kms_key_name);
  await deps.db.run((sql) => touchCredential(sql, record.id));
  return { ...record, value };
}

async function customProviderCredentials(
  deps: ResolveDeps,
  organizationId: string,
  configs: Record<string, ExecutionConfig>,
): Promise<Map<string, StoredCredential>> {
  const credentials = new Map<string, StoredCredential>();
  for (const [provider, credentialId] of customProviderCredentialIds(configs)) {
    let secret: SecretRow & { value: string };
    try {
      secret = await organizationCredentialValue(deps, organizationId, credentialId);
    } catch (error) {
      if (error instanceof CredentialNotFound) {
        throw new ResolveConfigError(`Custom provider ${providerLabel(provider)} credential is missing.`);
      }
      throw error;
    }
    validateCredentialProvider(provider, secret, true);
    credentials.set(provider, organizationProviderCredential(secret, credentialId));
  }
  return credentials;
}

/** Every chosen organization secret, read and checked. */
async function referencedCredentials(
  deps: ResolveDeps,
  organizationId: string,
  credentials: Map<string, StoredCredential>,
  customProviders: Set<string>,
): Promise<Map<string, StoredCredential>> {
  const resolved = new Map<string, StoredCredential>();
  for (const [provider, credential] of credentials) {
    if (credential.credential_id === null) {
      resolved.set(provider, credential);
      continue;
    }
    const secret = await organizationCredentialValue(deps, organizationId, credential.credential_id);
    validateCredentialProvider(provider, secret, customProviders.has(provider));
    resolved.set(provider, organizationProviderCredential(secret, credential.credential_id));
  }
  return resolved;
}

/**
 * The user's plan of this kind serving now (within `credentialIds`,
 * skipping plans holding `model`), with the models it holds; no credential
 * when none serves.
 */
async function userPlan(
  deps: ResolveDeps,
  userId: string | null,
  oauth: SubscriptionOAuthProvider,
  credentialIds: Set<string> | null,
  model?: string,
): Promise<PlanResolution> {
  const unavailable: PlanResolution = { credential: null, heldModels: new Set() };
  if (userId === null) return unavailable;
  // Only the user's own plain resolve moves their active plan.
  const moveActive = credentialIds === null && model === undefined;
  const { row, resetsAt } = await deps.db.run((sql) => userPlanToServe(sql, {
    userId,
    provider: oauth,
    credentialIds,
    model,
    moveActive,
  }));
  if (row === null) return resetsAt === null ? unavailable : { ...unavailable, resetsAt };
  const accessToken = await planAccessToken(deps, row);
  if (accessToken === null) return unavailable;
  await deps.db.run((sql) => touchLastUsed(sql, row));
  if (!accessToken.trim()) return unavailable;
  return {
    credential: stored("subscription", {
      key: accessToken.trim(),
      oauth_provider: oauth,
      subscription_credential_id: row.id,
      subscription_account: subscriptionAccount(row),
    }),
    heldModels: new Set(activeModelHolds(row).keys()),
  };
}

// A credential the cipher cannot open, or a
// refresh the provider refuses, fails the resolve (503) rather than reading as
// every plan held; a stored bundle that does not parse is only that plan
// unavailable (its `ValueError`), so other providers still serve.
async function planAccessToken(deps: ResolveDeps, row: SubscriptionRow): Promise<string | null> {
  let plaintext: string;
  try {
    plaintext = await deps.cipher.decrypt(row.ciphertext, row.kmsKeyName);
  } catch (error) {
    throw new RefreshFailed(error instanceof Error ? error.message : String(error));
  }
  try {
    storedCredential(row.oauthProvider, plaintext);
  } catch {
    return null;
  }
  try {
    return (await subscriptionAccess(deps.db, row, { cipher: deps.cipher, fetch: deps.fetch })).accessToken;
  } catch (error) {
    throw new RefreshFailed(error instanceof Error ? error.message : String(error));
  }
}

const EFFORTS: readonly string[] = REASONING_EFFORT_VALUES;
const EFFORT_INDEX = new Map<string, number>(EFFORTS.map((effort, index) => [effort, index]));

/** `_normalize_model_thinking_levels` replaying stored levels. */
function normalizeThinkingLevels(
  models: string[],
  configs: Record<string, ExecutionConfig>,
  current: unknown,
): Record<string, string[]> {
  if (current !== null && current !== undefined && !isPlainObject(current)) {
    throw new ResolveConfigError("Model thinking levels must be an object keyed by model ID.");
  }
  const configured = (current ?? {}) as Record<string, unknown>;
  const normalized: Record<string, string[]> = {};
  for (const model of models) {
    const supported = configs[model]?.supported_thinking_levels ?? null;
    const raw = Object.hasOwn(configured, model)
      ? configured[model]
      : [...(supported ?? EFFORTS)];
    if (!Array.isArray(raw)) throw new ResolveConfigError(`Thinking levels for model '${model}' must be a list.`);
    const levels = new Set<string>();
    const stale = new Set<string>();
    for (const rawLevel of raw) {
      if (typeof rawLevel !== "string") throw new ResolveConfigError(`Thinking levels for model '${model}' must be strings.`);
      const level = rawLevel.trim().toLowerCase();
      if (!EFFORT_INDEX.has(level)) {
        throw new ResolveConfigError(
          `Thinking level '${rawLevel}' for model '${model}' must be one of: ${REASONING_EFFORT_VALUES.join(", ")}.`,
        );
      }
      if (supported !== null && !supported.includes(level)) {
        const alias = normalizeRouterModelThinkingLevel(level, model, configs);
        if (alias !== level && alias !== null) {
          levels.add(alias);
          continue;
        }
        stale.add(level);
        continue;
      }
      levels.add(level);
    }
    if (levels.size === 0 && stale.size > 0 && supported !== null && supported.length > 0) {
      for (const staleLevel of stale) {
        let nearest = supported[0]!;
        const distance = (candidate: string) => Math.abs(EFFORT_INDEX.get(candidate)! - EFFORT_INDEX.get(staleLevel)!);
        for (const candidate of supported) {
          const better = distance(candidate) < distance(nearest)
            || (distance(candidate) === distance(nearest) && EFFORT_INDEX.get(candidate)! < EFFORT_INDEX.get(nearest)!);
          if (better) nearest = candidate;
        }
        levels.add(nearest);
      }
    }
    if (levels.size === 0) throw new ResolveConfigError(`Router model '${model}' must enable at least one thinking level.`);
    normalized[model] = EFFORTS.filter((level) => levels.has(level));
  }
  return normalized;
}

const OUTPUT_TOKEN_OVERRIDE_MAX = 999_999;

/** `_normalize_model_output_token_overrides` replaying stored overrides: bad entries drop. */
function normalizeOutputTokenOverrides(
  models: string[],
  thinkingLevels: Record<string, string[]>,
  current: unknown,
): Record<string, Record<string, number>> {
  const configured = isPlainObject(current) ? current : {};
  const enabled = new Set(models);
  const normalized: Record<string, Record<string, number>> = {};
  for (const [model, rawLevels] of Object.entries(configured)) {
    if (!enabled.has(model) || !isPlainObject(rawLevels)) continue;
    const enabledLevels = new Set(thinkingLevels[model] ?? []);
    const levels = new Map<string, number>();
    for (const [rawLevel, tokens] of Object.entries(rawLevels)) {
      const level = rawLevel.trim().toLowerCase();
      if (!EFFORT_INDEX.has(level) || !enabledLevels.has(level)) continue;
      if (typeof tokens !== "number" || !Number.isInteger(tokens) || tokens <= 0 || tokens > OUTPUT_TOKEN_OVERRIDE_MAX) continue;
      if (levels.has(level)) continue;
      levels.set(level, tokens);
    }
    if (levels.size > 0) {
      normalized[model] = Object.fromEntries(
        EFFORTS.filter((level) => levels.has(level)).map((level) => [level, levels.get(level)!]),
      );
    }
  }
  return normalized;
}

function mergedAverageOutputTokens(
  catalog: Record<string, number> | null,
  overrides: Record<string, number> | undefined,
): Record<string, number> | null {
  if (overrides === undefined || Object.keys(overrides).length === 0) return catalog;
  return { ...(catalog ?? {}), ...overrides };
}

/** `_normalize_fast_models` replaying the stored choice. */
function normalizeFastModels(models: string[], configs: Record<string, ExecutionConfig>, current: string[]): string[] {
  const enabled = new Set(models);
  const selected = new Set<string>();
  for (const raw of current) {
    if (!raw.trim()) throw new ResolveConfigError("Fast model IDs must be non-empty strings.");
    const model = raw.trim();
    if (!enabled.has(model)) continue;
    const config = configs[model];
    if (config === undefined || !config.supports_fast_mode || config.fast_mode_cost === null) continue;
    selected.add(model);
  }
  return models.filter((model) => selected.has(model));
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `CustomRouterConfig.from_storage` with each rule's level aliased to the model's own. */
function storedCustomConfig(value: unknown, configs: Record<string, ExecutionConfig>): unknown {
  if (value === null || value === undefined) return null;
  if (!isPlainObject(value)) throw new ResolveConfigError("custom_config must be an object.");
  const rules = value.rules;
  if (!Array.isArray(rules) || rules.length === 0) {
    throw new ResolveConfigError("custom_config.rules must be a non-empty array.");
  }
  return {
    rules: rules.map((rule, index) => {
      const label = `custom_config.rules[${index}]`;
      if (!isPlainObject(rule)) throw new ResolveConfigError(`${label} must be an object.`);
      const unknown = Object.keys(rule).filter((key) => !["when", "use", "thinking_level"].includes(key));
      if (unknown.length > 0) throw new ResolveConfigError(`Unknown ${label} fields: ${unknown.sort().join(", ")}.`);
      const when = typeof rule.when === "string" ? rule.when.trim() : "";
      if (!when) throw new ResolveConfigError(`${label}.when must be a non-empty string.`);
      if (when.length > 500) throw new ResolveConfigError(`${label}.when must be at most 500 characters.`);
      const use = typeof rule.use === "string" ? rule.use.trim() : "";
      if (!use) throw new ResolveConfigError(`${label}.use must be a non-empty string.`);
      let thinking: string | null = null;
      if (rule.thinking_level !== null && rule.thinking_level !== undefined) {
        thinking = typeof rule.thinking_level === "string" ? rule.thinking_level.trim().toLowerCase() : "";
        if (!EFFORT_INDEX.has(thinking)) {
          throw new ResolveConfigError(`${label}.thinking_level must be null or one of: ${REASONING_EFFORT_VALUES.join(", ")}.`);
        }
      }
      return { when, use, thinking_level: normalizeRouterModelThinkingLevel(thinking, use, configs) };
    }),
  };
}

function roleModels(value: unknown): { main: string | null; subagent: string | null } {
  if (value === null || value === undefined) return { main: null, subagent: null };
  const roles = value as Record<string, unknown>;
  const model = (role: string): string | null => {
    const raw = roles[role];
    if (raw === null || raw === undefined) return null;
    if (typeof raw !== "string" || !raw.trim()) throw new ResolveConfigError(`role_models.${role} must be null or a model id.`);
    return raw.trim();
  };
  return { main: model("main"), subagent: model("subagent") };
}

function rolePrompts(value: unknown): { main: string | null; subagent: string | null } {
  if (value === null || value === undefined) return { main: null, subagent: null };
  const roles = value as Record<string, unknown>;
  const prompt = (role: string): string | null => {
    const raw = roles[role];
    if (raw === null || raw === undefined) return null;
    if (typeof raw !== "string") throw new ResolveConfigError(`role_prompts.${role} must be null or text.`);
    const text = raw.trim();
    if (text.length > 4000) throw new ResolveConfigError(`role_prompts.${role} must be at most 4000 characters.`);
    return text || null;
  };
  return { main: prompt("main"), subagent: prompt("subagent") };
}

function costBody(cost: ModelCost): Record<string, unknown> {
  return {
    input: cost.input,
    output: cost.output,
    cached_input: cost.cached_input,
    cache_write: cost.cache_write,
    // An empty tier list is left out.
    ...(cost.tiers.length > 0
      ? {
          tiers: cost.tiers.map((tier) => ({
            input_tokens_above: tier.input_tokens_above,
            input: tier.input,
            output: tier.output,
            cached_input: tier.cached_input,
            cache_write: tier.cache_write,
          })),
        }
      : {}),
  };
}

/** One model's execution config, as resolve answers it. */
function modelConfigBody(config: ExecutionConfig): Record<string, unknown> {
  return {
    provider: config.provider,
    native_model_id: config.native_model_id,
    api: config.api,
    base_url: config.base_url,
    context_window: config.context_window,
    standard_context_limit: config.standard_context_limit,
    // Left out when unset.
    ...(config.max_output_tokens === null ? {} : { max_output_tokens: config.max_output_tokens }),
    supported_thinking_levels: config.supported_thinking_levels === null ? null : [...config.supported_thinking_levels],
    default_thinking_level: config.default_thinking_level,
    average_output_tokens: config.average_output_tokens,
    cost: costBody(config.cost),
    supports_managed_key: config.supports_managed_key,
    fast_mode: config.fast_mode,
    fast_mode_cost: config.fast_mode_cost === null ? null : costBody(config.fast_mode_cost),
    ...(config.headers === undefined ? {} : { headers: config.headers }),
  };
}

function scoreThinkingLevel(metadata: unknown): string | null {
  if (!isPlainObject(metadata) || typeof metadata.thinking_level !== "string") return null;
  const level = metadata.thinking_level.trim().toLowerCase();
  return EFFORT_INDEX.has(level) ? level : null;
}

function activeScore(metadata: unknown): boolean {
  if (!isPlainObject(metadata) || metadata.public_benchmark !== true) return true;
  return metadata.sync_status !== "inactive";
}

/** Score rows keyed by (model, level), keeping the row whose level is the closest alias. */
function dedupedScores<T>(
  scores: EvalScoreRow[],
  configs: Record<string, ExecutionConfig>,
  body: (score: EvalScoreRow, level: string | null) => T,
): T[] {
  const resolved = new Map<string, { rank: [number, number]; value: T }>();
  for (const score of scores) {
    const source = scoreThinkingLevel(score.metadata_json);
    const level = normalizeRouterModelThinkingLevel(source, score.model_id, configs);
    const key = JSON.stringify([score.model_id, level]);
    const rank = thinkingLevelAliasRank(source, level);
    const existing = resolved.get(key);
    if (existing !== undefined && compareRank(existing.rank, rank) <= 0) continue;
    resolved.set(key, { rank, value: body(score, level) });
  }
  return [...resolved.values()].map((entry) => entry.value);
}

function compareRank(a: [number, number], b: [number, number]): number {
  return a[0] - b[0] || a[1] - b[1];
}

export async function resolvedEvals(
  sql: SQL,
  organizationId: string,
  models: string[],
  configs: Record<string, ExecutionConfig>,
  includeReferenceScores: boolean,
): Promise<unknown[]> {
  const evals = await organizationEvals(sql, organizationId);
  const scores = await evalScores(sql, evals.map((record) => record.id), includeReferenceScores ? null : models);
  const enabled = new Set(models);
  return evals.map((record) => ({
    id: record.id,
    name: record.name,
    description: record.description,
    min_score: record.min_score,
    max_score: record.max_score,
    scores: dedupedScores(
      scores.filter((score) => score.eval_id === record.id && activeScore(score.metadata_json)
        && (includeReferenceScores || enabled.has(score.model_id))),
      configs,
      (score, level) => ({ model_id: score.model_id, score: score.score, notes: score.notes, thinking_level: level }),
    ),
  }));
}

async function freshPrefixHits(
  sql: SQL,
  routerId: string,
  principal: Principal,
  configs: Record<string, ExecutionConfig>,
): Promise<unknown[]> {
  if (!principal.prefixHashes?.length && !principal.conversationId) return [];
  const entries = await prefixEntries(sql, routerId, principal.prefixHashes, principal.conversationId, PREFIX_HASHES_MAX);
  // One hit per (conversation, hash, depth): the first one's place, the last one's row.
  const unique = new Map<string, (typeof entries)[number]>();
  for (const entry of entries) unique.set(JSON.stringify([entry.conversation_id, entry.prefix_hash, entry.message_depth]), entry);
  return [...unique.values()].map((entry) => ({
    hash: entry.prefix_hash,
    loose_hash: entry.loose_prefix_hash,
    conversation_id: entry.conversation_id,
    model: entry.model,
    provider: entry.provider,
    next_model: entry.next_model,
    next_reasoning_effort: normalizeRouterModelThinkingLevel(entry.next_reasoning_effort, entry.next_model, configs),
    message_depth: entry.message_depth,
    provider_block_depth: entry.provider_block_depth,
    prompt_anchor_depth: entry.prompt_anchor_depth,
    prompt_tokens: entry.prompt_tokens,
    benchmark_replay_depth: entry.benchmark_replay_depth,
    input_tokens: entry.input_tokens,
    cache_read_tokens: entry.cache_read_tokens,
    cache_write_tokens: entry.cache_write_tokens,
    tool_choice_fp: entry.tool_choice_fp,
    response_format_fp: entry.response_format_fp,
    reasoning_bucket: normalizeRouterModelThinkingLevel(entry.reasoning_bucket, entry.model, configs),
    lease_turns_remaining: entry.lease_turns_remaining,
    pending_lease_model: entry.pending_lease_model,
    pending_lease_reasoning_effort: entry.pending_lease_reasoning_effort,
    pending_lease_turns: entry.pending_lease_turns,
    pending_lease_reason: entry.pending_lease_reason,
    pending_lease_output_text: entry.pending_lease_output_text,
    reason: entry.reason,
    updated_at: entry.updated_at,
  }));
}

// Public eval rows change only when the benchmark sync writes them: reread once a minute.
const PUBLIC_CATALOG_REFRESH_MS = 60_000;
let publicCatalogCache: { at: number; evals: PublicEvalRow[]; scores: EvalScoreRow[] } | null = null;

/** Drops the cached public eval rows; for tests. */
export function resetPublicEvalCatalogForTests(): void {
  publicCatalogCache = null;
}

export async function publicEvalCatalog(db: RoutingDb, configs: Record<string, ExecutionConfig>): Promise<unknown[]> {
  if (publicCatalogCache === null || Date.now() - publicCatalogCache.at >= PUBLIC_CATALOG_REFRESH_MS) {
    const rows = await db.run(async (sql) => {
      const evals = await publicEvals(sql);
      // Inactive rows still carry the source a card is labelled with.
      const scores = await evalScores(sql, evals.map((record) => record.id), null);
      return { evals, scores };
    });
    publicCatalogCache = { at: Date.now(), ...rows };
  }
  const { evals, scores } = publicCatalogCache;
  const cards: unknown[] = [];
  for (const record of evals) {
    const own = scores.filter((score) => score.eval_id === record.id && isPlainObject(score.metadata_json)
      && score.metadata_json.public_benchmark === true);
    const source = own.map((score) => score.metadata_json as Record<string, unknown>).map((metadata) => {
      const values = ["source_id", "source_name", "source_url", "harness"].map((key) => metadata[key]);
      return values.every((value) => typeof value === "string" && value.length > 0) ? (values as string[]) : null;
    }).find((values) => values !== null);
    if (source === undefined) continue;
    cards.push({
      id: record.id,
      name: record.name,
      description: record.description ?? "",
      min_score: record.min_score,
      max_score: record.max_score,
      source_id: source[0],
      source_name: source[1],
      source_url: source[2],
      harness: source[3],
      updated_at: record.updated_at,
      scores: dedupedScores(own.filter((score) => activeScore(score.metadata_json)), configs, (score, level) => {
        const metadata = score.metadata_json as Record<string, unknown>;
        const text = (key: string) => (typeof metadata[key] === "string" ? (metadata[key] as string) : null);
        const count = metadata.sample_count;
        const cost = metadata.cost_per_task_usd;
        return {
          model_id: score.model_id,
          score: score.score,
          notes: score.notes,
          thinking_level: level,
          source_row_name: text("source_row_name"),
          source_date: text("source_date"),
          last_synced_at: text("last_synced_at"),
          sample_count: typeof count === "number" && Number.isInteger(count) && count > 0 ? count : null,
          cost_per_task_usd: typeof cost === "number" && Number.isFinite(cost) && cost >= 0 ? cost : null,
        };
      }),
    });
  }
  return cards;
}

