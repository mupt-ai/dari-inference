import { isRecord } from "@dari/router-core";
import { HttpError } from "../http/errors";
import type { ProviderContinuationState, ProviderIdentity } from "./types";

const PREFIX = "dari-pcs-v1.";
const FAMILY_PREFIX = "dari-pcs-";
const MAX_JSON_BYTES = 4 * 1024 * 1024;
const MAX_ENCODED_CHARS = Math.ceil(MAX_JSON_BYTES / 3) * 4;
const MAX_PROVIDER_LENGTH = 128;
const MAX_API_LENGTH = 128;
const MAX_MODEL_LENGTH = 512;
const MAX_ITEM_ID_LENGTH = 512;
const MAX_HOSTED_TOOL_CALL_IDS = 256;
const MAX_HOSTED_TOOL_CALL_OFFSET = 1_000_000;

type EnvelopeV1 = {
  v: 1;
  kind: ProviderContinuationState["kind"];
  source: ProviderIdentity;
  state: Record<string, string>;
};

export function encodeProviderContinuationState(value: ProviderContinuationState): string {
  const envelope = envelopeFor(value);
  validateEnvelope(envelope, 500);
  const json = JSON.stringify(envelope);
  if (Buffer.byteLength(json, "utf8") > MAX_JSON_BYTES) {
    throw invalidState(500, "Provider continuation state exceeds the encoded size limit.");
  }
  return `${PREFIX}${Buffer.from(json, "utf8").toString("base64url")}`;
}

export function decodeUntrustedProviderContinuationState(value: string): ProviderContinuationState | null {
  if (!value.startsWith(FAMILY_PREFIX)) return null;
  if (!value.startsWith(PREFIX)) {
    throw invalidState(400, "Provider continuation state version is not supported.");
  }

  const encoded = value.slice(PREFIX.length);
  if (!encoded || encoded.length > MAX_ENCODED_CHARS || !/^[A-Za-z0-9_-]+$/.test(encoded)) {
    throw invalidState(400, "Provider continuation state encoding is invalid.");
  }

  const bytes = Buffer.from(encoded, "base64url");
  if (bytes.length > MAX_JSON_BYTES || bytes.toString("base64url") !== encoded) {
    throw invalidState(400, "Provider continuation state encoding is invalid.");
  }

  let decoded: unknown;
  try {
    const json = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    decoded = JSON.parse(json);
  } catch {
    throw invalidState(400, "Provider continuation state payload is invalid.");
  }
  const envelope = validateEnvelope(decoded, 400);
  return stateFromEnvelope(envelope);
}

export function compatibleProviderContinuation(
  continuation: ProviderContinuationState | undefined,
  target: ProviderIdentity | null
): ProviderContinuationState | null {
  if (!continuation || !target || !sameProviderIdentity(continuation.source, target)) return null;
  if (continuation.kind === "openai_reasoning") {
    return target.api === "openai-responses" || target.api === "azure-openai-responses"
      ? continuation
      : null;
  }
  return target.api === "anthropic-messages" ? continuation : null;
}

export function sameProviderIdentity(a: ProviderIdentity, b: ProviderIdentity): boolean {
  return a.provider === b.provider && a.api === b.api && a.model === b.model;
}

export function providerIdentityFromModel(model: Record<string, unknown>): ProviderIdentity {
  if (typeof model.provider !== "string" || typeof model.api !== "string" || typeof model.id !== "string") {
    throw new HttpError(502, "Selected model metadata is missing provider identity.", "provider_configuration_error");
  }
  return { provider: model.provider, api: model.api, model: model.id };
}

function envelopeFor(value: ProviderContinuationState): EnvelopeV1 {
  if (value.kind === "openai_reasoning") {
    return {
      v: 1,
      kind: value.kind,
      source: value.source,
      state: {
        encrypted_content: value.encryptedContent,
        ...(value.providerItemId ? { item_id: value.providerItemId } : {}),
        ...(value.hostedToolCallIds?.length
          ? { hosted_tool_call_ids: JSON.stringify(value.hostedToolCallIds) }
          : {}),
        ...(value.hostedToolCallOffsets?.length
          ? { hosted_tool_call_offsets: JSON.stringify(value.hostedToolCallOffsets) }
          : {}),
      },
    };
  }
  if (value.kind === "anthropic_thinking") {
    return { v: 1, kind: value.kind, source: value.source, state: { thinking: value.thinking, signature: value.signature } };
  }
  return { v: 1, kind: value.kind, source: value.source, state: { data: value.data } };
}

function stateFromEnvelope(envelope: EnvelopeV1): ProviderContinuationState {
  if (envelope.kind === "openai_reasoning") {
    return {
      kind: envelope.kind,
      source: envelope.source,
      encryptedContent: envelope.state.encrypted_content,
      ...(envelope.state.item_id ? { providerItemId: envelope.state.item_id } : {}),
      ...(envelope.state.hosted_tool_call_ids
        ? {
            hostedToolCallIds: hostedToolCallIds(envelope.state.hosted_tool_call_ids, 400),
            ...(envelope.state.hosted_tool_call_offsets
              ? { hostedToolCallOffsets: hostedToolCallOffsets(envelope.state.hosted_tool_call_offsets, 400) }
              : {}),
          }
        : {}),
    };
  }
  if (envelope.kind === "anthropic_thinking") {
    return {
      kind: envelope.kind,
      source: envelope.source,
      thinking: envelope.state.thinking,
      signature: envelope.state.signature,
    };
  }
  return { kind: envelope.kind, source: envelope.source, data: envelope.state.data };
}

function validateEnvelope(value: unknown, status: 400 | 500): EnvelopeV1 {
  if (!isRecord(value) || !hasExactKeys(value, ["v", "kind", "source", "state"]) || value.v !== 1) {
    throw invalidState(status, "Provider continuation state schema is invalid.");
  }
  if (
    value.kind !== "openai_reasoning" &&
    value.kind !== "anthropic_thinking" &&
    value.kind !== "anthropic_redacted_thinking"
  ) {
    throw invalidState(status, "Provider continuation state kind is invalid.");
  }
  const source = validateSource(value.source, status);
  const state = validateState(value.kind, value.state, status);
  return { v: 1, kind: value.kind, source, state };
}

function validateSource(value: unknown, status: 400 | 500): ProviderIdentity {
  if (!isRecord(value) || !hasExactKeys(value, ["provider", "api", "model"])) {
    throw invalidState(status, "Provider continuation state source is invalid.");
  }
  return {
    provider: boundedString(value.provider, MAX_PROVIDER_LENGTH, status, "provider"),
    api: boundedString(value.api, MAX_API_LENGTH, status, "api"),
    model: boundedString(value.model, MAX_MODEL_LENGTH, status, "model"),
  };
}

function validateState(
  kind: ProviderContinuationState["kind"],
  value: unknown,
  status: 400 | 500
): Record<string, string> {
  if (!isRecord(value)) throw invalidState(status, "Provider continuation state payload is invalid.");
  if (kind === "openai_reasoning") {
    const keys = Object.keys(value);
    const keysValid = keys.includes("encrypted_content")
      && keys.every((key) =>
        key === "encrypted_content"
        || key === "item_id"
        || key === "hosted_tool_call_ids"
        || key === "hosted_tool_call_offsets"
      );
    if (!keysValid) throw invalidState(status, "OpenAI continuation state schema is invalid.");
    if (value.hosted_tool_call_offsets !== undefined && value.hosted_tool_call_ids === undefined) {
      throw invalidState(status, "OpenAI continuation state schema is invalid.");
    }
    const ids = value.hosted_tool_call_ids !== undefined
      ? hostedToolCallIds(nonEmptyString(value.hosted_tool_call_ids, status, "hosted_tool_call_ids"), status)
      : undefined;
    const offsets = value.hosted_tool_call_offsets !== undefined
      ? hostedToolCallOffsets(nonEmptyString(value.hosted_tool_call_offsets, status, "hosted_tool_call_offsets"), status)
      : undefined;
    if (ids && offsets && ids.length !== offsets.length) {
      throw invalidState(status, "OpenAI hosted tool continuation state is invalid.");
    }
    return {
      encrypted_content: nonEmptyString(value.encrypted_content, status, "encrypted_content"),
      ...(value.item_id !== undefined
        ? { item_id: boundedString(value.item_id, MAX_ITEM_ID_LENGTH, status, "item_id") }
        : {}),
      ...(ids ? { hosted_tool_call_ids: JSON.stringify(ids) } : {}),
      ...(offsets ? { hosted_tool_call_offsets: JSON.stringify(offsets) } : {}),
    };
  }
  if (kind === "anthropic_thinking") {
    if (!hasExactKeys(value, ["thinking", "signature"])) throw invalidState(status, "Anthropic thinking state schema is invalid.");
    if (typeof value.thinking !== "string") throw invalidState(status, "Anthropic thinking text is invalid.");
    return { thinking: value.thinking, signature: nonEmptyString(value.signature, status, "signature") };
  }
  if (!hasExactKeys(value, ["data"])) throw invalidState(status, "Anthropic redacted thinking state schema is invalid.");
  return { data: nonEmptyString(value.data, status, "data") };
}

function hostedToolCallIds(value: string, status: 400 | 500): string[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    throw invalidState(status, "OpenAI hosted tool continuation state is invalid.");
  }
  if (!Array.isArray(parsed) || parsed.length === 0 || parsed.length > MAX_HOSTED_TOOL_CALL_IDS) {
    throw invalidState(status, "OpenAI hosted tool continuation state is invalid.");
  }
  return parsed.map((id) => boundedString(id, MAX_ITEM_ID_LENGTH, status, "hosted_tool_call_id"));
}

function hostedToolCallOffsets(value: string, status: 400 | 500): number[] {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    throw invalidState(status, "OpenAI hosted tool continuation state is invalid.");
  }
  if (!Array.isArray(parsed) || parsed.length === 0 || parsed.length > MAX_HOSTED_TOOL_CALL_IDS) {
    throw invalidState(status, "OpenAI hosted tool continuation state is invalid.");
  }
  return parsed.map((offset) => {
    if (!Number.isSafeInteger(offset) || offset === 0 || Math.abs(offset) > MAX_HOSTED_TOOL_CALL_OFFSET) {
      throw invalidState(status, "OpenAI hosted tool continuation state is invalid.");
    }
    return offset as number;
  });
}

function boundedString(value: unknown, maxLength: number, status: 400 | 500, field: string): string {
  const text = nonEmptyString(value, status, field);
  if (text.length > maxLength) throw invalidState(status, `Provider continuation state ${field} is too long.`);
  return text;
}

function nonEmptyString(value: unknown, status: 400 | 500, field: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw invalidState(status, `Provider continuation state ${field} must be a non-empty string.`);
  }
  return value;
}

function hasExactKeys(value: Record<string, unknown>, expected: string[]): boolean {
  const keys = Object.keys(value).sort();
  const expectedKeys = [...expected].sort();
  return keys.length === expectedKeys.length && keys.every((key, index) => key === expectedKeys[index]);
}

function invalidState(status: 400 | 500, message: string): HttpError {
  return new HttpError(status, message, "invalid_provider_continuation_state", "input.reasoning.encrypted_content");
}
