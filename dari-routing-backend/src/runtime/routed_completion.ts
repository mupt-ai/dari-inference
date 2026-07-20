import { errorResponse } from "../http/errors";
import type { InteractionRequest } from "../interaction/types";
import { assertCreditAvailableBeforeRouting } from "../telemetry/usage";
import { prepareRoutedCompletion } from "./prepare_routed_completion";
import type { RoutedProtocol } from "./routed_protocol";
import { runPreparedRoutedCompletion } from "./routed_runtime";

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
  const prepared = await prepareRoutedCompletion({
    request: args.request,
    routerId: args.routerId,
    apiKey: args.apiKey,
    interaction: args.payload,
    protocol: { responseBody: args.responseBody, streamBody: args.streamBody },
    receivedAt,
    startedMs,
  }).catch((error: unknown) => ({ error }));
  if ("error" in prepared) return errorResponse(prepared.error);

  try {
    assertCreditAvailableBeforeRouting(prepared.billable, prepared.credentials);
    return await runPreparedRoutedCompletion({ prepared });
  } catch (error) {
    prepared.reporter.reportFailure(error);
    return errorResponse(error);
  }
}
