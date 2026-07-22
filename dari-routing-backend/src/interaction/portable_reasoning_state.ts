import { isRecord } from "@dari/router-core";

import { HttpError } from "../http/errors";
import type { ProviderIdentity } from "./types";

const PREFIX = "dari-ir-v1.";
const FAMILY_PREFIX = "dari-ir-";
const MAX_JSON_BYTES = 4 * 1024;
const MAX_ENCODED_CHARS = Math.ceil(MAX_JSON_BYTES / 3) * 4;

export type PortableReasoningState = {
  source?: ProviderIdentity;
  itemId?: string;
};

export function encodePortableReasoningState(state: PortableReasoningState): string {
  const source = state.source ? providerIdentity(state.source, 500) : undefined;
  const itemId = state.itemId ? boundedString(state.itemId, 512, "item ID", 500) : undefined;
  const payload = {
    v: 1,
    ...(source ? { source } : {}),
    ...(itemId ? { id: itemId } : {}),
  };
  const json = JSON.stringify(payload);
  if (Buffer.byteLength(json, "utf8") > MAX_JSON_BYTES) {
    throw invalidPortableState(500, "Portable reasoning state exceeds the encoded size limit.");
  }
  return `${PREFIX}${Buffer.from(json, "utf8").toString("base64url")}`;
}

export function decodeUntrustedPortableReasoningState(value: string): PortableReasoningState | null {
  if (!value.startsWith(FAMILY_PREFIX)) return null;
  if (!value.startsWith(PREFIX)) {
    throw invalidPortableState(400, "Portable reasoning state version is not supported.");
  }

  const encoded = value.slice(PREFIX.length);
  if (!encoded || encoded.length > MAX_ENCODED_CHARS || !/^[A-Za-z0-9_-]+$/.test(encoded)) {
    throw invalidPortableState(400, "Portable reasoning state encoding is invalid.");
  }
  const bytes = Buffer.from(encoded, "base64url");
  if (bytes.length > MAX_JSON_BYTES || bytes.toString("base64url") !== encoded) {
    throw invalidPortableState(400, "Portable reasoning state encoding is invalid.");
  }

  let decoded: unknown;
  try {
    decoded = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw invalidPortableState(400, "Portable reasoning state payload is invalid.");
  }
  if (!isRecord(decoded) || decoded.v !== 1) {
    throw invalidPortableState(400, "Portable reasoning state schema is invalid.");
  }
  const keys = Object.keys(decoded);
  if (!keys.every((key) => key === "v" || key === "source" || key === "id")) {
    throw invalidPortableState(400, "Portable reasoning state schema is invalid.");
  }
  return {
    ...(decoded.source !== undefined ? { source: providerIdentity(decoded.source, 400) } : {}),
    ...(decoded.id !== undefined ? { itemId: boundedString(decoded.id, 512, "item ID", 400) } : {}),
  };
}

function providerIdentity(value: unknown, status: 400 | 500): ProviderIdentity {
  if (!isRecord(value) || !hasExactKeys(value, ["provider", "api", "model"])) {
    throw invalidPortableState(status, "Portable reasoning state source is invalid.");
  }
  return {
    provider: boundedString(value.provider, 128, "provider", status),
    api: boundedString(value.api, 128, "API", status),
    model: boundedString(value.model, 512, "model", status),
  };
}

function hasExactKeys(value: Record<string, unknown>, keys: string[]): boolean {
  const actual = Object.keys(value);
  return actual.length === keys.length && keys.every((key) => actual.includes(key));
}

function boundedString(value: unknown, maxLength: number, field: string, status: 400 | 500): string {
  if (typeof value !== "string" || !value || value.length > maxLength) {
    throw invalidPortableState(status, `Portable reasoning state ${field} is invalid.`);
  }
  return value;
}

function invalidPortableState(status: 400 | 500, message: string): HttpError {
  return new HttpError(status, message, "invalid_provider_continuation_state");
}
