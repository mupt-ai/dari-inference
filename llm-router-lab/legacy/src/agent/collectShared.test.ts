import { describe, expect, it } from "vitest";
import { DEFAULT_FORK_SANDBOX_CONCURRENCY } from "./defaults.js";
import { normalizeForkSandboxConcurrency } from "./collectShared.js";

describe("fork sandbox concurrency normalization", () => {
  it("defaults live sandbox concurrency to the fork sandbox default", () => {
    expect(normalizeForkSandboxConcurrency(undefined)).toBe(DEFAULT_FORK_SANDBOX_CONCURRENCY);
  });

  it("allows an explicit live sandbox concurrency up to the maximum", () => {
    expect(normalizeForkSandboxConcurrency(12)).toBe(12);
    expect(() => normalizeForkSandboxConcurrency(101)).toThrow(/at most 100/);
  });

  it("requires a positive integer live sandbox concurrency", () => {
    expect(() => normalizeForkSandboxConcurrency(0)).toThrow(/positive integer/);
    expect(() => normalizeForkSandboxConcurrency(1.5)).toThrow(/positive integer/);
  });
});
