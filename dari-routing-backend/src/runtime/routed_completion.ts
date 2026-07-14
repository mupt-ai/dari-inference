import { errorResponse, HttpError } from "../http/errors";
import type { InteractionRequest } from "../interaction/types";
import {
  executeNonStreaming,
  executeStreaming,
  prepareProviderExecution,
  startProviderCompletion,
  startProviderStream,
  type ProviderExecution,
  type StartedCompletion,
  type StartedStream,
} from "../providers/execution";
import {
  candidatesForSpeculation,
  isSelectorStrategy,
  routeDecision,
} from "../strategies/route_decision";
import { RequestReporter, scrubSecrets } from "../telemetry/report";
import { assertCreditAvailableBeforeRouting } from "../telemetry/usage";
import {
  isRecord,
  sameRoutingCandidate,
  type RoutingDecision,
} from "../types";
import { prepareRoutedCompletion, type PreparedRoutedCompletion } from "./prepare_routed_completion";
import type { RoutedProtocol } from "./routed_protocol";

type SpeculativeExecution = {
  decision: RoutingDecision;
  execution: ProviderExecution;
} & (
  | { transport: "completion"; started: StartedCompletion }
  | { transport: "stream"; started: StartedStream }
);

export async function handleRoutedCompletion(args: {
  request: Request;
  routerId: string;
  apiKey: string;
  payload: InteractionRequest;
  responseBody: RoutedProtocol["responseBody"];
  streamBody: RoutedProtocol["streamBody"];
}): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const prepared = await prepareRoutedCompletion({
      request: args.request,
      routerId: args.routerId,
      apiKey: args.apiKey,
      interaction: args.payload,
      protocol: { responseBody: args.responseBody, streamBody: args.streamBody },
      receivedAt,
      startedMs,
    });
    reporter = prepared.reporter;
    assertCreditAvailableBeforeRouting(prepared.billable, prepared.credentials);

    const speculative = await startSpeculativeExecution(prepared);
    let decision: RoutingDecision;
    let reportBarrier: Promise<RoutingDecision> | undefined;
    if (speculative) {
      decision = speculative.decision;
      reporter.attachDecision(decision);
      reportBarrier = selectDecision(prepared, decision);
    } else {
      decision = await selectDecision(prepared, null);
    }
    const execution = speculative?.execution ?? providerExecution(prepared, decision);
    const common = {
      requestId: prepared.requestId,
      interaction: prepared.interaction,
      decision,
      execution,
      reporter,
      protocol: prepared.protocol,
      reportBarrier,
    };

    return prepared.interaction.stream
      ? await executeStreaming({
          ...common,
          startedStream: speculative?.transport === "stream" ? speculative.started : undefined,
        })
      : await executeNonStreaming({
          ...common,
          startedCompletion:
            speculative?.transport === "completion" ? speculative.started : undefined,
        });
  } catch (error) {
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}

async function startSpeculativeExecution(
  prepared: PreparedRoutedCompletion,
): Promise<SpeculativeExecution | null> {
  const { credentials, interaction, routing } = prepared;
  if (
    credentials.speculative_routing !== true ||
    credentials.credit_exhausted ||
    !isSelectorStrategy(routing.strategy) ||
    !routing.previousDecision
  ) {
    return null;
  }
  const candidates = candidatesForSpeculation({
    strategy: routing.strategy,
    candidates: routing.candidates,
    credentials,
    previousDecision: routing.previousDecision,
    costEstimates: routing.costEstimates,
  });
  const previous = {
    model: routing.previousDecision.model,
    reasoningEffort: routing.previousDecision.reasoningEffort,
  };
  if (!candidates.some((candidate) => sameRoutingCandidate(candidate, previous))) {
    return null;
  }

  const decision: RoutingDecision = {
    selectedModel: previous.model,
    reasoningEffort: previous.reasoningEffort,
    reason:
      routing.previousDecision.reason ||
      "Continuing the previous model while selecting the next route.",
  };
  try {
    const execution = providerExecution(prepared, decision);
    if (interaction.stream) {
      const started = await startProviderStream({ interaction, execution });
      return { transport: "stream", decision, execution, started };
    }
    const started = startProviderCompletion({ interaction, execution });
    return { transport: "completion", decision, execution, started };
  } catch (error) {
    console.error(
      "speculative provider setup failed",
      scrubSecrets(error instanceof Error ? error.message : String(error)),
    );
    return null;
  }
}

async function selectDecision(
  prepared: PreparedRoutedCompletion,
  servingDecision: RoutingDecision | null,
): Promise<RoutingDecision> {
  const { credentials, payload, reporter, routing } = prepared;
  try {
    const routed = await routeDecision({
      strategy: routing.strategy,
      payload,
      candidates: routing.candidates,
      credentials,
      previousDecision: routing.previousDecision,
      costEstimates: routing.costEstimates,
      conversationId: routing.conversationId,
    });
    if (routed.details) reporter.attachDecisionDetails(routed.details);
    if (servingDecision) {
      if (!routed.run) {
        throw new Error("Speculative routing completed without a selector run.");
      }
      reporter.attachSpeculativeSelectorRun(routed.run, servingDecision);
      reporter.attachDecisionDetails({
        speculative_routing: {
          serving_model: servingDecision.selectedModel,
          serving_reasoning_effort: servingDecision.reasoningEffort,
          next_model: routed.decision.selectedModel,
          next_reasoning_effort: routed.decision.reasoningEffort,
        },
      });
    } else if (routed.run) {
      reporter.attachSelectorRun(routed.run);
    } else {
      reporter.attachDecision(routed.decision);
    }
    return routed.decision;
  } catch (error) {
    const details = isRecord(error) && isRecord(error.decisionDetails)
      ? error.decisionDetails
      : null;
    if (details) reporter.attachDecisionDetails(details);
    if (!servingDecision) {
      reporter.reportSelectorFailure(error);
      throw error;
    }

    const code = error instanceof HttpError ? error.code : "selector_execution_failed";
    console.error(
      "speculative routing selector failed",
      JSON.stringify({
        code,
        message: scrubSecrets(error instanceof Error ? error.message : String(error)),
      }),
    );
    reporter.attachDecision(servingDecision);
    reporter.attachDecisionDetails({
      speculative_routing: {
        serving_model: servingDecision.selectedModel,
        serving_reasoning_effort: servingDecision.reasoningEffort,
        next_model: servingDecision.selectedModel,
        next_reasoning_effort: servingDecision.reasoningEffort,
        selector_error_code: code,
      },
    });
    return servingDecision;
  }
}

function providerExecution(
  prepared: PreparedRoutedCompletion,
  decision: RoutingDecision,
): ProviderExecution {
  return prepareProviderExecution({
    decision,
    credentials: prepared.credentials,
    billable: prepared.billable,
    routerId: prepared.routerId,
    pricing: prepared.routing.pricing,
    conversationId: prepared.routing.conversationId,
    promptCacheKey: prepared.interaction.promptCacheKey,
  });
}
