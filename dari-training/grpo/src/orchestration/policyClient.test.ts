import { createServer, type IncomingMessage, type ServerResponse } from "node:http";

import { afterEach, describe, expect, it } from "vitest";

import { GrpoPolicyClient } from "./policyClient.js";

const servers: Array<ReturnType<typeof createServer>> = [];

afterEach(async () => {
  await Promise.all(
    servers.splice(0).map(
      async (server) => await new Promise<void>((resolve) => server.close(() => resolve())),
    ),
  );
});

describe("GRPO policy client", () => {
  it("validates base-model policy health", async () => {
    const endpoint = await serveJson({
      schemaVersion: 1,
      kind: "grpo_policy_health",
      model: "Qwen/Qwen3.6-35B-A3B",
      initialization: "base_model",
      policyVersion: 0,
      appliedUpdateCount: 0,
      lastAppliedUpdate: null,
      healthy: true,
      error: null,
    });

    await expect(new GrpoPolicyClient(endpoint).health()).resolves.toMatchObject({
      initialization: "base_model",
      policyVersion: 0,
      lastAppliedUpdate: null,
    });
  });

  it("reads the thinking segment length off a policy sample", async () => {
    const sample = {
      schemaVersion: 1,
      kind: "grpo_policy_sample",
      completion: '{"action":"A"}',
      reasoning: "Action A is sufficient.",
      completionTokenIds: [7, 9, 4, 5],
      tokenLogprobs: [-0.4, 0, -0.1, -0.2],
      thinkingTokenCount: 2,
      forcedThinkingSuffixTokenCount: 1,
      policyVersion: 3,
    };
    const request = { messages: [{ role: "user" as const, content: "route" }], actions: ["A", "B"], seed: 1 };

    await expect(
      new GrpoPolicyClient(await serveJson(sample)).sample(request),
    ).resolves.toMatchObject({
      reasoning: "Action A is sufficient.",
      thinkingTokenCount: 2,
      forcedThinkingSuffixTokenCount: 1,
    });
  });

  it("returns the last durable update result from policy health", async () => {
    const result = {
      schemaVersion: 1,
      kind: "grpo_policy_update",
      previousPolicyVersion: 9,
      policyVersion: 10,
      decisionCount: 120,
      skippedDecisionCount: 0,
      loss: 0.1,
      clipFraction: 0.2,
      checkpointPath: "/checkpoints/run/checkpoint-0010",
    };
    const endpoint = await serveJson({
      schemaVersion: 1,
      kind: "grpo_policy_health",
      model: "Qwen/Qwen3.6-35B-A3B",
      initialization: "resumed_checkpoint",
      policyVersion: 10,
      appliedUpdateCount: 10,
      lastAppliedUpdate: { updateId: "group-10", result },
      healthy: true,
      error: null,
    });

    await expect(new GrpoPolicyClient(endpoint).health()).resolves.toMatchObject({
      policyVersion: 10,
      lastAppliedUpdate: { updateId: "group-10", result },
    });
  });

  it("rejects an unrecognized initialization mode", async () => {
    const endpoint = await serveJson({
      schemaVersion: 1,
      kind: "grpo_policy_health",
      model: "router",
      initialization: "sft_adapter",
      policyVersion: 0,
      appliedUpdateCount: 0,
      healthy: true,
      error: null,
    });

    await expect(new GrpoPolicyClient(endpoint).health()).rejects.toThrow(
      "invalid initialization mode",
    );
  });

  it("sends an optional bearer token", async () => {
    let authorization = "";
    let connection = "";
    const endpoint = await serveJson(
      {
        schemaVersion: 1,
        kind: "grpo_policy_health",
        model: "Qwen/Qwen3.6-35B-A3B",
        initialization: "base_model",
        policyVersion: 0,
        appliedUpdateCount: 0,
        healthy: true,
        error: null,
      },
      (request) => {
        authorization = String(request.headers.authorization ?? "");
        connection = String(request.headers.connection ?? "");
      },
    );

    await new GrpoPolicyClient(endpoint, { bearerToken: "secret" }).health();
    expect(authorization).toBe("Bearer secret");
    expect(connection).toBe("close");
  });

  it("reports decisions skipped by the bounded training window", async () => {
    const endpoint = await serveJson({
      schemaVersion: 1,
      kind: "grpo_policy_update",
      previousPolicyVersion: 0,
      policyVersion: 1,
      decisionCount: 41,
      skippedDecisionCount: 9,
      loss: 0.25,
      clipFraction: 0.1,
      checkpointPath: "/checkpoints/run/checkpoint-0001",
    });

    await expect(
      new GrpoPolicyClient(endpoint).update({
        updateId: "group-1",
        policyVersion: 0,
        decisions: [
          {
            messages: [{ role: "user", content: "route" }],
            actions: ["A", "B"],
            leaseTurns: [],
            completionTokenIds: [1],
            oldTokenLogprobs: [-0.5],
            thinkingTokenCount: 0,
            forcedThinkingSuffixTokenCount: 0,
            advantage: 1,
            weight: 1,
          },
        ],
      }),
    ).resolves.toMatchObject({ decisionCount: 41, skippedDecisionCount: 9 });
  });

  it("retries transient update failures with the same update id", async () => {
    let requestCount = 0;
    const endpoint = await serve((request, response) => {
      requestCount += 1;
      if (requestCount === 1) {
        response.writeHead(408, { "content-type": "text/plain" });
        response.end("Missing request, possibly due to expiry or cancellation");
        return;
      }
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({
        schemaVersion: 1,
        kind: "grpo_policy_update",
        previousPolicyVersion: 14,
        policyVersion: 15,
        decisionCount: 165,
        skippedDecisionCount: 0,
        loss: 0.1,
        clipFraction: 0.2,
        checkpointPath: "/checkpoints/run/checkpoint-0015",
      }));
    });

    const result = await new GrpoPolicyClient(endpoint, {
      updateRetryAttempts: 2,
      updateRetryInitialBackoffMs: 0,
    }).update({
      updateId: "group-5",
      policyVersion: 14,
      decisions: [{
        messages: [{ role: "user", content: "route" }],
        actions: ["A", "B"],
        leaseTurns: [],
        completionTokenIds: [1],
        oldTokenLogprobs: [-0.5],
        thinkingTokenCount: 0,
        forcedThinkingSuffixTokenCount: 0,
        advantage: 1,
        weight: 1,
      }],
    });

    expect(result.policyVersion).toBe(15);
    expect(requestCount).toBe(2);
  });

  it("does not retry deterministic update failures", async () => {
    let requestCount = 0;
    const endpoint = await serve((_request, response) => {
      requestCount += 1;
      response.writeHead(400, { "content-type": "text/plain" });
      response.end("policy version mismatch");
    });

    await expect(
      new GrpoPolicyClient(endpoint, {
        updateRetryAttempts: 3,
        updateRetryInitialBackoffMs: 0,
      }).update({
        updateId: "group-5",
        policyVersion: 14,
        decisions: [{
          messages: [{ role: "user", content: "route" }],
          actions: ["A", "B"],
          leaseTurns: [],
          completionTokenIds: [1],
          oldTokenLogprobs: [-0.5],
          thinkingTokenCount: 0,
          forcedThinkingSuffixTokenCount: 0,
          advantage: 1,
          weight: 1,
        }],
      }),
    ).rejects.toThrow("returned 400");
    expect(requestCount).toBe(1);
  });
});

async function serveJson(
  body: Record<string, unknown>,
  inspectRequest?: (request: IncomingMessage) => void,
): Promise<string> {
  return await serve((request, response) => {
    inspectRequest?.(request);
    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify(body));
  });
}

async function serve(
  handler: (request: IncomingMessage, response: ServerResponse) => void,
): Promise<string> {
  const server = createServer(handler);
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (address === null || typeof address === "string") throw new Error("server did not bind");
  return `http://127.0.0.1:${address.port}`;
}
