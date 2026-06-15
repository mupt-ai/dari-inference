import { expect, test } from "bun:test";

import {
  normalizedCredentialName,
  validateCredentialName,
} from "../src/lib/credentials";

test("validates env-var-shaped credential names", () => {
  expect(validateCredentialName("OPENAI_API_KEY")).toBeNull();
  expect(validateCredentialName("_TOKEN2")).toBeNull();
  expect(validateCredentialName("  E2B_API_KEY  ")).toBeNull();

  expect(validateCredentialName("")).toBe("Credential name is required.");
  expect(validateCredentialName("1PASSWORD")).toContain("environment-variable name");
  expect(validateCredentialName("openai_api_key")).toContain("environment-variable name");
  expect(validateCredentialName("OPENAI-API-KEY")).toContain("environment-variable name");
});

test("normalizes credential names by trimming only", () => {
  expect(normalizedCredentialName("  OPENAI_API_KEY  ")).toBe("OPENAI_API_KEY");
  expect(normalizedCredentialName("openai_api_key")).toBe("openai_api_key");
});
