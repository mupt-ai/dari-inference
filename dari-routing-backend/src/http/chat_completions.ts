import { RequestReporter } from "../telemetry/report";
import { assertCreditAvailableBeforeRouting } from "../telemetry/usage";
import {
  executeChatCompletion,
  startSpeculativeCompletion,
} from "./chat_execution";
import { selectAndReportDecision } from "./chat_routing";
import { errorResponse } from "./errors";
import { prepareChatCompletion } from "./prepare_chat_completion";
import { tryExecuteSpeculativeStreaming } from "./speculative_stream";

export async function handleChatCompletions(
  request: Request,
  routerId: string,
): Promise<Response> {
  const receivedAt = new Date();
  const startedMs = Date.now();
  let reporter: RequestReporter | null = null;
  try {
    const prepared = await prepareChatCompletion({
      request,
      routerId,
      receivedAt,
      startedMs,
    });
    reporter = prepared.reporter;

    // Reject before the routing decision when every selection would be
    // credit-gated anyway, so exhausted orgs cannot burn selector spend.
    // Placed after reporter creation so the 402 lands in routing logs.
    assertCreditAvailableBeforeRouting(prepared.billable, prepared.credentials);

    const speculativeStream = await tryExecuteSpeculativeStreaming(prepared);
    if (speculativeStream) return speculativeStream;

    const speculativeProvider = startSpeculativeCompletion(prepared);
    const decision = await selectAndReportDecision(prepared);
    return await executeChatCompletion({ prepared, decision, speculativeProvider });
  } catch (error) {
    // Post-resolution failures (missing provider key, thrown provider calls)
    // are still logged; paths that already reported are no-ops here.
    reporter?.reportFailure(error);
    return errorResponse(error);
  }
}
