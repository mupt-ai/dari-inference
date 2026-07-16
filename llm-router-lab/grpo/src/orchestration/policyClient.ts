import type { JsonObject } from "../types.js";

export interface GrpoPolicySample extends JsonObject {
  schemaVersion: 1;
  kind: "grpo_policy_sample";
  completion: string;
  completionTokenIds: number[];
  tokenLogprobs: number[];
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
  completionTokenIds: number[];
  oldTokenLogprobs: number[];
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

export class GrpoPolicyClient {
  readonly endpoint: string;
  private readonly timeoutMs: number;
  private readonly bearerToken: string | undefined;
  private readonly updateRetryAttempts: number;
  private readonly updateRetryInitialBackoffMs: number;

  constructor(
    endpoint: string,
    options: {
      timeoutMs?: number;
      bearerToken?: string;
      updateRetryAttempts?: number;
      updateRetryInitialBackoffMs?: number;
    } = {},
  ) {
    this.endpoint = endpoint.replace(/\/$/, "");
    if (!this.endpoint) throw new Error("GRPO policy endpoint must not be empty");
    this.timeoutMs = options.timeoutMs ?? 120_000;
    this.bearerToken = options.bearerToken;
    if (this.bearerToken !== undefined && this.bearerToken.length === 0) {
      throw new Error("GRPO policy bearer token must not be empty");
    }
    this.updateRetryAttempts = options.updateRetryAttempts ?? 4;
    if (!Number.isSafeInteger(this.updateRetryAttempts) || this.updateRetryAttempts <= 0) {
      throw new Error("GRPO policy update retry attempts must be a positive safe integer");
    }
    this.updateRetryInitialBackoffMs = options.updateRetryInitialBackoffMs ?? 2_000;
    if (
      !Number.isSafeInteger(this.updateRetryInitialBackoffMs) ||
      this.updateRetryInitialBackoffMs < 0
    ) {
      throw new Error("GRPO policy update retry backoff must be a non-negative safe integer");
    }
  }

  async health(): Promise<GrpoPolicyHealth> {
    const response = await this.request("/health", {});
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
    const policyError = response["error"];
    if (policyError !== null && typeof policyError !== "string") {
      throw new Error("GRPO policy server returned an invalid health error");
    }
    const lastAppliedUpdate = response["lastAppliedUpdate"];
    let parsedLastAppliedUpdate: GrpoPolicyHealth["lastAppliedUpdate"] = null;
    if (lastAppliedUpdate !== undefined && lastAppliedUpdate !== null) {
      const record = jsonObject(
        lastAppliedUpdate,
        "GRPO policy health lastAppliedUpdate",
      );
      parsedLastAppliedUpdate = {
        updateId: requiredString(
          record["updateId"],
          "GRPO policy health lastAppliedUpdate updateId",
        ),
        result: parseGrpoPolicyUpdateResult(
          record["result"],
          "GRPO policy health lastAppliedUpdate result",
        ),
      };
    }
    return {
      schemaVersion: 1,
      kind: "grpo_policy_health",
      model: requiredString(response["model"], "GRPO policy model"),
      initialization,
      policyVersion: nonNegativeInteger(
        response["policyVersion"],
        "GRPO policy health policyVersion",
      ),
      appliedUpdateCount: nonNegativeInteger(
        response["appliedUpdateCount"],
        "GRPO policy health appliedUpdateCount",
      ),
      lastAppliedUpdate: parsedLastAppliedUpdate,
      healthy: response["healthy"],
      error: policyError,
    };
  }

  async sample(args: {
    messages: JsonObject[];
    actions: string[];
    seed: number;
  }): Promise<GrpoPolicySample> {
    const response = await this.request("/sample", {
      schemaVersion: 1,
      messages: args.messages,
      actions: args.actions,
      seed: args.seed,
    });
    if (response["schemaVersion"] !== 1 || response["kind"] !== "grpo_policy_sample") {
      throw new Error("GRPO policy server returned an invalid sample envelope");
    }
    const completion = requiredString(response["completion"], "GRPO policy sample completion");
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
    const policyVersion = nonNegativeInteger(
      response["policyVersion"],
      "GRPO policy sample policyVersion",
    );
    return {
      schemaVersion: 1,
      kind: "grpo_policy_sample",
      completion,
      completionTokenIds,
      tokenLogprobs,
      policyVersion,
    };
  }

  async update(args: {
    updateId: string;
    policyVersion: number;
    decisions: GrpoPolicyUpdateDecision[];
  }): Promise<GrpoPolicyUpdateResult> {
    if (args.updateId.length === 0) throw new Error("GRPO policy update id must not be empty");
    if (args.decisions.length === 0) throw new Error("GRPO policy update requires decisions");
    const body = {
      schemaVersion: 1,
      updateId: args.updateId,
      policyVersion: args.policyVersion,
      decisions: args.decisions,
    };
    let response: JsonObject | undefined;
    for (let attempt = 1; attempt <= this.updateRetryAttempts; attempt += 1) {
      try {
        response = await this.request("/update", body);
        break;
      } catch (error) {
        if (attempt === this.updateRetryAttempts || !isRetryablePolicyUpdateError(error)) {
          throw error;
        }
        await sleep(this.updateRetryInitialBackoffMs * attempt);
      }
    }
    if (response === undefined) throw new Error("GRPO policy update exhausted retries");
    return parseGrpoPolicyUpdateResult(response);
  }

  private async request(path: string, body: JsonObject): Promise<JsonObject> {
    let response: Response;
    try {
      response = await fetch(`${this.endpoint}${path}`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...(this.bearerToken === undefined
            ? {}
            : { authorization: `Bearer ${this.bearerToken}` }),
        },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(this.timeoutMs),
      });
    } catch (error) {
      throw new Error(`GRPO policy server request failed for ${path}: ${errorMessage(error)}`);
    }
    const text = await response.text();
    if (!response.ok) {
      throw new Error(`GRPO policy server ${path} returned ${response.status}: ${text.slice(0, 500)}`);
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error(`GRPO policy server ${path} returned invalid JSON`);
    }
    return jsonObject(parsed, `GRPO policy server ${path} response`);
  }
}

export function parseGrpoPolicyUpdateResult(
  value: unknown,
  label = "GRPO policy update",
): GrpoPolicyUpdateResult {
  const response = jsonObject(value, label);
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
    policyVersion: nonNegativeInteger(
      response["policyVersion"],
      `${label} policyVersion`,
    ),
    decisionCount: nonNegativeInteger(
      response["decisionCount"],
      `${label} decisionCount`,
    ),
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
    checkpointPath: requiredString(
      response["checkpointPath"],
      `${label} checkpointPath`,
    ),
  };
}

function isRetryablePolicyUpdateError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  return /request failed for \/update|\/update returned (?:408|429|500|502|503|504):|\/update returned invalid JSON/i.test(
    message,
  );
}

async function sleep(delayMs: number): Promise<void> {
  if (delayMs === 0) return;
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

function jsonObject(value: unknown, label: string): JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as JsonObject;
}

function requiredString(value: unknown, label: string): string {
  if (typeof value !== "string" || value.length === 0) throw new Error(`${label} must be a string`);
  return value;
}

function integerArray(value: unknown, label: string): number[] {
  if (!Array.isArray(value) || value.some((entry) => !Number.isSafeInteger(entry) || entry < 0)) {
    throw new Error(`${label} must be an array of non-negative integers`);
  }
  return value as number[];
}

function numberArray(value: unknown, label: string): number[] {
  if (!Array.isArray(value) || value.some((entry) => typeof entry !== "number" || !Number.isFinite(entry))) {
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

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
