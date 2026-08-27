import { jsonRecord, requiredString } from "@mupt-ai/dari-router/policy-engine";

import type { JsonObject } from "../types.js";

export interface GrpoPolicySample extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_policy_sample";
  completion: string;
  // Decoded sampled reasoning, excluding forced protocol suffix tokens.
  // Optional for resumed artifacts written before lease history existed.
  reasoning?: string;
  completionTokenIds: number[];
  tokenLogprobs: number[];
  // Leading completion tokens forming the thinking segment; the rest is the
  // constrained action.
  thinkingTokenCount: number;
  // Trailing thinking tokens the server forced rather than sampled (the
  // closer, plus the budget-exhaustion transition when the budget ran out).
  forcedThinkingSuffixTokenCount: number;
  policyVersion: number;
}

export interface GrpoPolicyHealth extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_policy_health";
  model: string;
  initialization: "base_model" | "resumed_checkpoint";
  policyVersion: number;
  appliedUpdateCount: number;
  lastAppliedUpdate: {
    updateId: string;
    result: GrpoPolicyUpdateResult;
  } | null;
  healthy: boolean;
  error: string | null;
}

export interface GrpoPolicyUpdateDecision extends JsonObject {
  messages: JsonObject[];
  actions: string[];
  // The lease menu the decision sampled against; the recompute side rebuilds
  // the same action-by-lease completion set from it.
  leaseTurns: number[];
  completionTokenIds: number[];
  oldTokenLogprobs: number[];
  thinkingTokenCount: number;
  forcedThinkingSuffixTokenCount: number;
  advantage: number;
  weight: number;
}

export interface GrpoPolicyUpdateResult extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_policy_update";
  previousPolicyVersion: number;
  policyVersion: number;
  decisionCount: number;
  skippedDecisionCount?: number;
  loss: number;
  clipFraction: number;
  checkpointPath: string;
}

export function parsePolicyHealth(value: unknown): GrpoPolicyHealth {
  const response = jsonRecord(value, "GRPO policy health");
  if (response["schemaVersion"] !== 1 || response["kind"] !== "grpo_policy_health") {
    throw new Error("GRPO policy server returned an invalid health envelope");
  }
  const initialization = response["initialization"];
  if (initialization !== "base_model" && initialization !== "resumed_checkpoint") {
    throw new Error("GRPO policy server returned an invalid initialization mode");
  }
  if (typeof response["healthy"] !== "boolean") {
    throw new Error("GRPO policy server returned an invalid health status");
  }
  const error = response["error"];
  if (error !== null && typeof error !== "string") {
    throw new Error("GRPO policy server returned an invalid health error");
  }
  const lastApplied = response["lastAppliedUpdate"];
  return {
    schemaVersion: 1,
    kind: "grpo_policy_health",
    model: requiredString(response["model"], "GRPO policy model"),
    initialization,
    policyVersion: nonNegativeInteger(response["policyVersion"], "GRPO policy health policyVersion"),
    appliedUpdateCount: nonNegativeInteger(
      response["appliedUpdateCount"],
      "GRPO policy health appliedUpdateCount",
    ),
    lastAppliedUpdate:
      lastApplied === null || lastApplied === undefined
        ? null
        : parseLastAppliedUpdate(lastApplied),
    healthy: response["healthy"],
    error,
  };
}

function parseLastAppliedUpdate(value: unknown): GrpoPolicyHealth["lastAppliedUpdate"] {
  const record = jsonRecord(value, "GRPO policy health lastAppliedUpdate");
  return {
    updateId: requiredString(record["updateId"], "GRPO policy health lastAppliedUpdate updateId"),
    result: parsePolicyUpdateResult(
      record["result"],
      "GRPO policy health lastAppliedUpdate result",
    ),
  };
}

export function parsePolicySample(value: unknown): GrpoPolicySample {
  const response = jsonRecord(value, "GRPO policy sample");
  if (response["schemaVersion"] !== 1 || response["kind"] !== "grpo_policy_sample") {
    throw new Error("GRPO policy server returned an invalid sample envelope");
  }
  const completionTokenIds = integerArray(
    response["completionTokenIds"],
    "GRPO policy sample completionTokenIds",
  );
  const tokenLogprobs = numberArray(
    response["tokenLogprobs"],
    "GRPO policy sample tokenLogprobs",
  );
  if (completionTokenIds.length === 0 || completionTokenIds.length !== tokenLogprobs.length) {
    throw new Error("GRPO policy sample token ids and logprobs must have the same non-zero length");
  }
  const thinkingTokenCount = nonNegativeInteger(
    response["thinkingTokenCount"],
    "GRPO policy sample thinkingTokenCount",
  );
  const forcedThinkingSuffixTokenCount = nonNegativeInteger(
    response["forcedThinkingSuffixTokenCount"],
    "GRPO policy sample forcedThinkingSuffixTokenCount",
  );
  if (
    forcedThinkingSuffixTokenCount > thinkingTokenCount ||
    (thinkingTokenCount > 0 && forcedThinkingSuffixTokenCount === 0)
  ) {
    throw new Error(
      "GRPO policy sample forced thinking suffix must cover the closer and fit the thinking segment",
    );
  }
  return {
    schemaVersion: 1,
    kind: "grpo_policy_sample",
    completion: requiredString(response["completion"], "GRPO policy sample completion"),
    ...(response["reasoning"] === undefined
      ? {}
      : { reasoning: stringValue(response["reasoning"], "GRPO policy sample reasoning") }),
    completionTokenIds,
    tokenLogprobs,
    thinkingTokenCount,
    forcedThinkingSuffixTokenCount,
    policyVersion: nonNegativeInteger(
      response["policyVersion"],
      "GRPO policy sample policyVersion",
    ),
  };
}

function stringValue(value: unknown, label: string): string {
  if (typeof value !== "string") throw new Error(`${label} must be a string`);
  return value;
}

export function parsePolicyUpdateResult(
  value: unknown,
  label = "GRPO policy update",
): GrpoPolicyUpdateResult {
  const response = jsonRecord(value, label);
  if (response["schemaVersion"] !== 1 || response["kind"] !== "grpo_policy_update") {
    throw new Error(`${label} has an invalid envelope`);
  }
  return {
    schemaVersion: 1,
    kind: "grpo_policy_update",
    previousPolicyVersion: nonNegativeInteger(
      response["previousPolicyVersion"],
      `${label} previousPolicyVersion`,
    ),
    policyVersion: nonNegativeInteger(response["policyVersion"], `${label} policyVersion`),
    decisionCount: nonNegativeInteger(response["decisionCount"], `${label} decisionCount`),
    ...(response["skippedDecisionCount"] === undefined
      ? {}
      : {
          skippedDecisionCount: nonNegativeInteger(
            response["skippedDecisionCount"],
            `${label} skippedDecisionCount`,
          ),
        }),
    loss: finiteNumber(response["loss"], `${label} loss`),
    clipFraction: finiteNumber(response["clipFraction"], `${label} clipFraction`),
    checkpointPath: requiredString(response["checkpointPath"], `${label} checkpointPath`),
  };
}

function integerArray(value: unknown, label: string): number[] {
  if (!Array.isArray(value) || value.some((entry) => !Number.isSafeInteger(entry) || entry < 0)) {
    throw new Error(`${label} must be an array of non-negative integers`);
  }
  return value as number[];
}

function numberArray(value: unknown, label: string): number[] {
  if (
    !Array.isArray(value) ||
    value.some((entry) => typeof entry !== "number" || !Number.isFinite(entry))
  ) {
    throw new Error(`${label} must be an array of finite numbers`);
  }
  return value as number[];
}

function nonNegativeInteger(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) {
    throw new Error(`${label} must be a non-negative integer`);
  }
  return value;
}

function finiteNumber(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`${label} must be finite`);
  }
  return value;
}
