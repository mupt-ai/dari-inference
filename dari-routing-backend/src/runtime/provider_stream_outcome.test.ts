import { expect, test } from "bun:test";

import {
  isRetryableProviderFailure,
  providerFailureFromCaught,
} from "./provider_stream_outcome";

test("classifies only transient provider failures as retryable", () => {
  expect(isRetryableProviderFailure({ statusCode: 429 })).toBe(true);
  expect(isRetryableProviderFailure({ status: 503 })).toBe(true);
  expect(isRetryableProviderFailure(new Error("socket hang up"))).toBe(true);
  expect(
    isRetryableProviderFailure({
      stopReason: "error",
      errorMessage: "Connection error.",
    }),
  ).toBe(true);
  expect(
    isRetryableProviderFailure({
      stopReason: "error",
      errorMessage: "deadline exceeded",
    }),
  ).toBe(true);
  expect(
    isRetryableProviderFailure({
      stopReason: "error",
      errorMessage: "401 invalid API key",
    }),
  ).toBe(false);
  expect(
    isRetryableProviderFailure({
      stopReason: "error",
      errorMessage: "context length exceeded",
    }),
  ).toBe(false);
  expect(isRetryableProviderFailure({ stopReason: "error" })).toBe(false);
});

test("classifies overloaded provider messages as retryable", () => {
  expect(
    isRetryableProviderFailure(
      new Error("Our servers are currently overloaded. Please try again later."),
    ),
  ).toBe(true);
  expect(
    isRetryableProviderFailure({
      stopReason: "error",
      errorMessage: "Codex error: Our servers are currently overloaded. Please try again later.",
    }),
  ).toBe(true);
  expect(isRetryableProviderFailure({ code: "overloaded" })).toBe(true);
});

test("preserves structured status while excluding terminal error codes", () => {
  expect(
    isRetryableProviderFailure(
      providerFailureFromCaught({ status: 429, message: "Provider is busy" }),
    ),
  ).toBe(true);
  expect(
    isRetryableProviderFailure(
      providerFailureFromCaught({
        status: 502,
        code: "provider_configuration_error",
        message: "No base URL is configured",
      }),
    ),
  ).toBe(false);
});
