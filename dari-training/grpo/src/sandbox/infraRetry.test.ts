import { describe, expect, it } from "vitest";

import { isRetryableSandboxInfrastructureError } from "./infraRetry.js";

describe("sandbox infrastructure retry classification", () => {
  it("retries policy request timeouts returned as HTTP 408", () => {
    expect(
      isRetryableSandboxInfrastructureError(
        new Error("GRPO policy server /sample returned 408: Missing request, possibly due to expiry or cancellation"),
      ),
    ).toBe(true);
  });

  it("retries transient policy server failures returned as HTTP 500", () => {
    expect(
      isRetryableSandboxInfrastructureError(
        new Error("GRPO policy server /sample returned 500: modal-http: InternalFailure: Server has lost track of input"),
      ),
    ).toBe(true);
  });

  it("retries Modal filesystem operations canceled by gRPC infrastructure", () => {
    expect(
      isRetryableSandboxInfrastructureError(
        new Error(
          "/modal.task_command_router.TaskCommandRouter/TaskSnapshotFilesystem CANCELLED: operation was canceled",
        ),
      ),
    ).toBe(true);
  });

  it("does not retry deterministic command failures", () => {
    expect(
      isRetryableSandboxInfrastructureError(
        new Error("command exited with code 2: invalid argument"),
      ),
    ).toBe(false);
  });
});
