export type ReportBarrierResult =
  | { ok: true }
  | { ok: false; error: Error };

export type ReportBarrier = Promise<ReportBarrierResult>;

/**
 * Observe report-ordering work immediately and expose settlement as data.
 * Execution paths must still await the result before recording their terminal
 * outcome, while selector fallback keeps the original rejecting promise.
 */
export function settleReportBarrier(task: Promise<unknown>): ReportBarrier {
  return task.then<ReportBarrierResult, ReportBarrierResult>(
    () => ({ ok: true }),
    (error: unknown) => ({ ok: false, error: normalizedBarrierError(error) }),
  );
}

function normalizedBarrierError(error: unknown): Error {
  if (error instanceof Error) return error;
  return new Error("Routing report barrier rejected without an Error.", {
    cause: error,
  });
}
