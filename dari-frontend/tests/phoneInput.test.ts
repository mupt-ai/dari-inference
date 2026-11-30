import { describe, expect, test } from "bun:test";

import { toE164 } from "../src/lib/phone";

describe("toE164", () => {
  test("prefixes the selected country's dial code", () => {
    expect(toE164("US", "(555) 123-4567")).toBe("+15551234567");
    expect(toE164("GB", "07700 900123")).toBe("+447700900123");
  });

  test("does not prefix a US number that already has its 1", () => {
    expect(toE164("US", "1-555-123-4567")).toBe("+15551234567");
  });

  test("a number with its own + or 00 prefix wins", () => {
    expect(toE164("US", "+44 7700 900123")).toBe("+447700900123");
    expect(toE164("US", "0044 7700 900123")).toBe("+447700900123");
  });

  test("rejects too-short numbers", () => {
    expect(toE164("US", "123")).toBeNull();
  });
});
