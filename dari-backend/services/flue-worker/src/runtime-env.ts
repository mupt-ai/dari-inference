import { createHmac } from "node:crypto";
import path from "node:path";

export type RuntimeEnvMessage = {
  sessionId: string;
  organizationId: string;
  userId?: string | null;
  manifest: Record<string, unknown>;
};

export type RuntimeEnvFlueConfig = {
  routingRouterId?: string;
};

export type RuntimeEnvSettings = {
  workDir: string;
  pathEnv?: string;
  routingBaseUrl?: string;
  routingInternalToken?: string;
  routingTokenTtlSeconds?: number;
  nowSeconds?: () => number;
};

export type DeclaredSecretResolver = (
  names: string[],
) => Promise<Map<string, string>>;

export async function buildRuntimeEnv(args: {
  message: RuntimeEnvMessage;
  flue: RuntimeEnvFlueConfig;
  settings: RuntimeEnvSettings;
  resolveSecrets: DeclaredSecretResolver;
}): Promise<Record<string, string>> {
  const env: Record<string, string> = {
    PATH: args.settings.pathEnv ?? "/usr/local/bin:/usr/bin:/bin",
    HOME: path.join(args.settings.workDir, "home", args.message.sessionId),
    NODE_ENV: "production",
  };
  Object.assign(env, manifestEnv(args.message.manifest));
  Object.assign(
    env,
    await declaredSecretEnv(args.message.manifest, args.resolveSecrets),
  );
  Object.assign(
    env,
    scopedRoutingEnv({
      organizationId: args.message.organizationId,
      userId: args.message.userId,
      routerId: args.flue.routingRouterId,
      baseUrl: args.settings.routingBaseUrl,
      internalToken: args.settings.routingInternalToken,
      ttlSeconds: args.settings.routingTokenTtlSeconds ?? 60 * 60,
      nowSeconds: args.settings.nowSeconds,
    }),
  );
  return env;
}

export function manifestEnv(manifest: Record<string, unknown>): Record<string, string> {
  const sandbox = objectValue(manifest.sandbox);
  const rawEnv = objectValue(sandbox?.env);
  const env: Record<string, string> = {};
  for (const [key, value] of Object.entries(rawEnv ?? {})) {
    if (typeof value === "string") env[key] = value;
  }
  return env;
}

export async function declaredSecretEnv(
  manifest: Record<string, unknown>,
  resolveSecrets: DeclaredSecretResolver,
): Promise<Record<string, string>> {
  const names = declaredSecretNames(manifest);
  if (names.length === 0) return {};

  const resolved = await resolveSecrets(names);
  const missing = names.filter((name) => !resolved.has(name));
  if (missing.length > 0) {
    throw new Error(`Declared runtime secrets were not found: ${missing.join(", ")}.`);
  }

  const env: Record<string, string> = {};
  for (const name of names) env[name] = resolved.get(name) ?? "";
  return env;
}

export function declaredSecretNames(manifest: Record<string, unknown>): string[] {
  const sandbox = objectValue(manifest.sandbox);
  const raw = Array.isArray(sandbox?.secrets) ? sandbox.secrets : [];
  const names: string[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    if (typeof item !== "string") continue;
    const name = item.trim();
    if (!name || seen.has(name)) continue;
    seen.add(name);
    names.push(name);
  }
  return names;
}

export function scopedRoutingEnv(args: {
  organizationId: string;
  userId?: string | null;
  routerId?: string;
  baseUrl?: string;
  internalToken?: string;
  ttlSeconds: number;
  nowSeconds?: () => number;
}): Record<string, string> {
  const routerId = args.routerId?.trim();
  if (!routerId) return {};

  const baseUrl = args.baseUrl?.trim();
  const internalToken = args.internalToken?.trim();
  const missing = [
    ...(baseUrl ? [] : ["DARI_ROUTING_URL"]),
    ...(internalToken ? [] : ["DARI_ROUTING_INTERNAL_TOKEN"]),
  ];
  if (missing.length > 0) {
    throw new Error(
      `Flue routing router ${routerId} is configured, but ${missing.join(" and ")} ${missing.length === 1 ? "is" : "are"} not configured for the worker.`,
    );
  }

  const base = baseUrl!.replace(/\/$/, "");
  return {
    DARI_ROUTING_URL: `${base}/${routerId}`,
    DARI_ROUTING_BASE_URL: base,
    DARI_ROUTING_MODEL: "dari/routing",
    DARI_ROUTING_API_KEY: runtimeRoutingToken({
      organizationId: args.organizationId,
      userId: args.userId,
      routerId,
      secret: internalToken!,
      ttlSeconds: args.ttlSeconds,
      nowSeconds: args.nowSeconds,
    }),
  };
}

export function runtimeRoutingToken(args: {
  organizationId: string;
  userId?: string | null;
  routerId: string;
  secret: string;
  ttlSeconds: number;
  nowSeconds?: () => number;
}): string {
  const nowSeconds = args.nowSeconds ?? (() => Math.floor(Date.now() / 1000));
  const payload = Buffer.from(
    JSON.stringify({
      organization_id: args.organizationId,
      ...(args.userId ? { user_id: args.userId } : {}),
      router_id: args.routerId,
      exp: nowSeconds() + args.ttlSeconds,
    }),
  ).toString("base64url");
  const signature = createHmac("sha256", args.secret)
    .update(payload)
    .digest("base64url");
  return `dari_runtime_${payload}.${signature}`;
}

function objectValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
