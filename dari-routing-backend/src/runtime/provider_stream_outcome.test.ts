import { expect, test } from "bun:test";

import { providerFailureFromCaught } from "./provider_stream_outcome";

test("preserves structured provider failure details for reporting", () => {
  expect(
    providerFailureFromCaught({
      status: 502,
      code: "provider_configuration_error",
      error: { message: "No base URL is configured" },
    }),
  ).toEqual({
    stopReason: "error",
    errorMessage: "Provider request failed.",
    content: [],
    status: 502,
    code: "provider_configuration_error",
    error: { message: "No base URL is configured" },
  });
});
