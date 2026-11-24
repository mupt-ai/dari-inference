import { createHash } from "node:crypto";

import { captureOperationalError } from "../observability/sentry";
import type { ResolveOutcome } from "./resolve";

/**
 * Where resolve is answered: `python` asks the control plane (the default),
 * `shadow` serves the control plane's answer and also composes one here to
 * compare, `direct` serves the one composed here.
 */
export type ResolveMode = "python" | "shadow" | "direct";

export function resolveMode(env: Record<string, string | undefined> = process.env): ResolveMode {
  const mode = env.DARI_ROUTING_RESOLVE_MODE?.trim() || "python";
  if (mode === "python" || mode === "shadow" || mode === "direct") return mode;
  throw new Error(`Unknown DARI_ROUTING_RESOLVE_MODE ${JSON.stringify(mode)}.`);
}

// One shadow resolve at a time per instance: it can hold at most one of the
// routing pool's connections, and a request whose shadow would wait is not
// compared at all rather than queued.
const SHADOW_MAX_IN_FLIGHT = 1;
let shadowInFlight = 0;

export type ShadowDiff = { path: string; python: unknown; direct: unknown };

/**
 * Compose resolve here in the background and compare it with the control
 * plane's answer. Never throws and never delays the request: a mismatch or a
 * failure is logged and sent to Sentry with the differing paths only.
 */
export function shadowResolve(
  routerId: string,
  python: ResolveOutcome,
  compose: () => Promise<ResolveOutcome>,
): Promise<ShadowDiff[] | null> | null {
  if (shadowInFlight >= SHADOW_MAX_IN_FLIGHT) return null;
  shadowInFlight += 1;
  const done = (async (): Promise<ShadowDiff[] | null> => {
    try {
      const direct = await compose();
      const diffs = resolveDiffs(python, direct);
      if (diffs.length > 0) {
        console.warn(JSON.stringify({ event: "routing_resolve_shadow_mismatch", router_id: routerId, diffs }));
        captureOperationalError(
          new Error(`Shadow resolve differs at ${diffs.map((diff) => diff.path).join(", ")}`),
          { code: "routing_resolve_shadow_mismatch", routerId },
        );
      }
      return diffs;
    } catch (error) {
      console.warn(JSON.stringify({
        event: "routing_resolve_shadow_failed",
        router_id: routerId,
        error: error instanceof Error ? error.message : String(error),
      }));
      captureOperationalError(error, { code: "routing_resolve_shadow_failed", routerId });
      return null;
    } finally {
      shadowInFlight -= 1;
    }
  })();
  return done;
}

const MAX_DIFFS = 20;
const MAX_VALUE_LENGTH = 200;

/** The paths where two answers differ, secrets compared by digest and never shown. */
export function resolveDiffs(python: ResolveOutcome, direct: ResolveOutcome): ShadowDiff[] {
  const diffs: ShadowDiff[] = [];
  walk(redacted(python), redacted(direct), "", diffs);
  return diffs;
}

function redacted(outcome: ResolveOutcome): unknown {
  const body = structuredClone(outcome.body) as Record<string, any>;
  const digest = (value: unknown) =>
    typeof value === "string" ? `sha256:${createHash("sha256").update(value).digest("hex").slice(0, 12)}` : value;
  if (isObject(body)) {
    for (const map of [body.provider_keys]) {
      if (isObject(map)) for (const key of Object.keys(map)) map[key] = digest(map[key]);
    }
    if (isObject(body.provider_credentials)) {
      for (const credential of Object.values(body.provider_credentials)) {
        if (isObject(credential)) credential.apiKey = digest(credential.apiKey);
      }
    }
    if (isObject(body.provider_auth)) {
      for (const auth of Object.values(body.provider_auth)) {
        if (!isObject(auth)) continue;
        for (const field of ["access_key_id", "secret_access_key", "session_token", "external_id"]) {
          if (field in auth) auth[field] = digest(auth[field]);
        }
      }
    }
  }
  return { status: outcome.status, body };
}

function walk(a: unknown, b: unknown, path: string, diffs: ShadowDiff[]): void {
  if (diffs.length >= MAX_DIFFS) return;
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) {
      diffs.push({ path: `${path}.length`, python: a.length, direct: b.length });
    }
    for (let index = 0; index < Math.min(a.length, b.length); index++) walk(a[index], b[index], `${path}[${index}]`, diffs);
    return;
  }
  if (isObject(a) && isObject(b)) {
    for (const key of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
      walk(a[key], b[key], path ? `${path}.${key}` : key, diffs);
    }
    return;
  }
  if (a === b) return;
  diffs.push({ path, python: shown(a), direct: shown(b) });
}

function shown(value: unknown): unknown {
  const text = JSON.stringify(value);
  return text !== undefined && text.length > MAX_VALUE_LENGTH ? `${text.slice(0, MAX_VALUE_LENGTH)}…` : value;
}

function isObject(value: unknown): value is Record<string, any> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
