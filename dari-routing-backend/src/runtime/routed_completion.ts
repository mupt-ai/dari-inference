import { errorResponse } from "../http/errors";
import type { InteractionRequest } from "../interaction/types";
import { RequestReporter } from "../telemetry/report";
import { assertCreditAvailableBeforeRouting } from "../telemetry/usage";
import { prepareRoutedCompletion } from "./prepare_routed_completion";
import type { RoutedProtocol } from "./routed_protocol";
import { executeRoutedCompletion, startSpeculativeCompletion } from "./routed_execution";
import { selectAndReportDecision } from "./select_routed_decision";
import { tryExecuteSpeculativeStreaming } from "./speculative_stream";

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

    // Keep the credit gate after reporter construction so a rejection is
    // logged, but before either selector or speculative provider spend.
    assertCreditAvailableBeforeRouting(prepared.billable, prepared.credentials);

    const speculativeStream = await tryExecuteSpeculativeStreaming(prepared);
    if (speculativeStream) return speculativeStream;

    const speculativeProvider = startSpeculativeCompletion(prepared);
    const decision = await selectAndReportDecision(prepared);
    return await executeRoutedCompletion({ prepared, decision, speculativeProvider });
  } catch (error) {
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}
