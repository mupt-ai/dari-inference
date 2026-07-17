import type { ModelRef } from "../types.js";
import { DEFAULT_SANDBOX_THINKING_LEVEL } from "./defaults.js";
import { canonicalModelRef, formatModelRef } from "../models/modelRegistry.js";

export function sameModel(left: ModelRef, right: ModelRef): boolean {
  const normalizedLeft = canonicalModelRef(left);
  const normalizedRight = canonicalModelRef(right);
  return (
    normalizedLeft.provider === normalizedRight.provider &&
    normalizedLeft.model === normalizedRight.model &&
    effectiveThinkingLevel(normalizedLeft) === effectiveThinkingLevel(normalizedRight)
  );
}

function effectiveThinkingLevel(model: ModelRef): string {
  return model.thinkingLevel ?? DEFAULT_SANDBOX_THINKING_LEVEL;
}

export function sameOptionalModel(left: ModelRef | undefined, right: ModelRef | undefined): boolean {
  if (left === undefined || right === undefined) return left === right;
  return sameModel(left, right);
}

export function safeModelName(model: ModelRef): string {
  return modelIdentity(model).replace(/[^a-zA-Z0-9_.-]+/g, "_");
}

export function modelIdentity(model: ModelRef): string {
  return formatModelRef(canonicalModelRef(model));
}

export function substitutionKey(turnIndex: number, model: ModelRef): string {
  return `${turnIndex}:${modelIdentity(model)}`;
}
