import type { JsonObject } from "../types.js";
import {
  parsePolicyHealth,
  parsePolicySample,
  parsePolicyUpdateResult,
  type GrpoPolicyHealth,
  type GrpoPolicySample,
  type GrpoPolicyUpdateDecision,
  type GrpoPolicyUpdateResult,
} from "./policyProtocol.js";

interface GrpoPolicyClientOptions {
  timeoutMs?: number;
  bearerToken?: string;
  updateRetryAttempts?: number;
  updateRetryInitialBackoffMs?: number;
}

export class GrpoPolicyClient {
  readonly endpoint: string;
  private readonly timeoutMs: number;
  private readonly bearerToken: string | undefined;
  private readonly updateRetryAttempts: number;
  private readonly updateRetryInitialBackoffMs: number;

  constructor(endpoint: string, options: GrpoPolicyClientOptions = {}) {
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
    return parsePolicyHealth(await this.request("/health", {}));
  }

  async sample(args: {
    messages: JsonObject[];
    actions: string[];
    seed: number;
    leaseTurns?: number[];
  }): Promise<GrpoPolicySample> {
    const body = {
      schemaVersion: 1,
      messages: args.messages,
      actions: args.actions,
      seed: args.seed,
      leaseTurns: args.leaseTurns ?? [],
    };
    // The policy server is reached over an SSH tunnel that can blip during a
    // multi-day run. A lost /sample response is safe to retry: the request is
    // stateless server-side and the recorded decision uses whichever response
    // actually arrives.
    let lastError: unknown;
    for (let attempt = 1; attempt <= SAMPLE_CONNECTION_RETRY_ATTEMPTS; attempt += 1) {
      try {
        return parsePolicySample(await this.request("/sample", body));
      } catch (error) {
        lastError = error;
        if (!isTransientConnectionError(error) || attempt === SAMPLE_CONNECTION_RETRY_ATTEMPTS) {
          throw error;
        }
        await new Promise((resolve) =>
          setTimeout(resolve, SAMPLE_CONNECTION_RETRY_BACKOFF_MS * attempt),
        );
      }
    }
    throw lastError instanceof Error ? lastError : new Error(String(lastError));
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
    for (let attempt = 1; attempt <= this.updateRetryAttempts; attempt += 1) {
      try {
        return parsePolicyUpdateResult(await this.request("/update", body));
      } catch (error) {
        if (attempt === this.updateRetryAttempts || !isRetryablePolicyUpdateError(error)) {
          throw error;
        }
        await sleep(this.updateRetryInitialBackoffMs * attempt);
      }
    }
    throw new Error("GRPO policy update exhausted retries");
  }

  private async request(path: string, body: JsonObject): Promise<unknown> {
    let response: Response;
    try {
      response = await fetch(`${this.endpoint}${path}`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          // The directly attached trainer uses Python's HTTP/1.0 server,
          // which closes every response. Bun otherwise tries to reuse that
          // closed socket on the next request and deterministically resets it.
          connection: "close",
          ...(this.bearerToken === undefined
            ? {}
            : { authorization: `Bearer ${this.bearerToken}` }),
        },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(this.timeoutMs),
        // Bun's fetch enforces its own ~5-minute idle timeout when the server
        // streams no response bytes, which kills long synchronous policy
        // updates; the AbortSignal above remains the real deadline.
        ...({ timeout: false } as unknown as Record<string, never>),
      });
    } catch (error) {
      throw new Error(`GRPO policy server request failed for ${path}: ${errorMessage(error)}`);
    }
    const text = await response.text();
    if (!response.ok) {
      throw new Error(
        `GRPO policy server ${path} returned ${response.status}: ${text.slice(0, 500)}`,
      );
    }
    try {
      return JSON.parse(text) as unknown;
    } catch {
      throw new Error(`GRPO policy server ${path} returned invalid JSON`);
    }
  }
}

function isRetryablePolicyUpdateError(error: unknown): boolean {
  const message = errorMessage(error);
  return /request failed for \/update|\/update returned (?:408|429|500|502|503|504):|\/update returned invalid JSON/i.test(
    message,
  );
}

async function sleep(delayMs: number): Promise<void> {
  if (delayMs > 0) await new Promise((resolve) => setTimeout(resolve, delayMs));
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

const SAMPLE_CONNECTION_RETRY_ATTEMPTS = 4;
const SAMPLE_CONNECTION_RETRY_BACKOFF_MS = 5_000;

function isTransientConnectionError(error: unknown): boolean {
  const message = errorMessage(error);
  return /socket|ECONNRESET|ECONNREFUSED|closed unexpectedly|network|fetch failed/i.test(message);
}
