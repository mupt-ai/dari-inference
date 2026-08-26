import { expect, test } from "bun:test";

import { scrubSecretValues, scrubSecrets } from "./scrub";

test("scrubs explicit AWS credential values from nested provider output", () => {
  const secrets = ["AKIAEXAMPLE", "secret-example", "session-example"];
  const value = scrubSecretValues(
    {
      errorMessage:
        "AWS rejected AKIAEXAMPLE with secret-example and session-example",
      nested: ["session-example", { value: "AKIAEXAMPLE" }],
    },
    secrets,
  );

  expect(value).toEqual({
    errorMessage: "AWS rejected … with … and …",
    nested: ["…", { value: "…" }],
  });
});

test("continues to scrub API keys without explicit secret context", () => {
  expect(scrubSecrets("invalid sk-verysecretkey9876 provided")).toBe(
    "invalid sk-… provided",
  );
});
