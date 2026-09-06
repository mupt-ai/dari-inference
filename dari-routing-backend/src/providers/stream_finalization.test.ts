import { describe, expect, test } from "bun:test";

import type { RoutingDecision } from "@mupt-ai/dari-router/policy-engine";

import type { InteractionRequest } from "../interaction/types";
import type { RoutedProtocol } from "../runtime/routed_protocol";
import {
  createExperimentRoutedRuntimeReporter,
  type ReportableProviderOutcome,
} from "../runtime/runtime_reporter";
import { createStreamFinalizer } from "./stream_finalization";

function finalizerWith(args: {
  reportBarrier: Promise<unknown>;
  cancelBarrierCapMs: number;
}) {
  const outcomes: ReportableProviderOutcome["status"][] = [];
  let prefixWaits = 0;
  const reporter = {
    ...createExperimentRoutedRuntimeReporter(),
    reportProviderOutcome(outcome: ReportableProviderOutcome) {
      outcomes.push(outcome.status);
    },
    async waitForPrefixEntryWrite() {
      prefixWaits += 1;
    },
  };
  const finalize = createStreamFinalizer({
    requestId: "req_test",
    interaction: {} as InteractionRequest,
    decision: {} as RoutingDecision,
    execution: {
      model: "test/model",
      conversationId: "conv_test",
      usageContext: undefined,
    },
    reporter,
    protocol: {} as RoutedProtocol,
    providerLatencyMs: () => 1,
    role: "primary",
    attempt: 1,
    reportBarrier: args.reportBarrier,
    cancelBarrierCapMs: args.cancelBarrierCapMs,
  });
  return { finalize, outcomes, prefixWaits: () => prefixWaits };
}

describe("stream finalizer report barrier", () => {
  test("a cancel stops waiting for the selector at the cap", async () => {
    const neverSettles = new Promise<never>(() => {});
    const { finalize, outcomes, prefixWaits } = finalizerWith({
      reportBarrier: neverSettles,
      cancelBarrierCapMs: 20,
    });

    const startedAt = performance.now();
    await finalize({ status: "aborted", message: null }, false);

    expect(performance.now() - startedAt).toBeLessThan(1_000);
    expect(outcomes).toEqual(["aborted"]);
    expect(prefixWaits()).toBe(0);
  });

  test("the normal close keeps waiting for the selector", async () => {
    let releaseBarrier = () => {};
    const barrier = new Promise<void>((resolve) => {
      releaseBarrier = resolve;
    });
    const { finalize, outcomes, prefixWaits } = finalizerWith({
      reportBarrier: barrier,
      cancelBarrierCapMs: 20,
    });

    const finalization = finalize({ status: "aborted", message: null }, true);
    await Bun.sleep(60);
    expect(outcomes).toEqual([]);

    releaseBarrier();
    await finalization;
    expect(outcomes).toEqual(["aborted"]);
    expect(prefixWaits()).toBe(1);
  });
});
