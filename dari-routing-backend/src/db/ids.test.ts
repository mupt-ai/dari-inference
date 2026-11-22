import { expect, test } from "bun:test";

import { newId } from "./ids";

test("IDs take the control plane's form: prefix, underscore, 32 hex digits", () => {
  expect(newId("usr")).toMatch(/^usr_[0-9a-f]{32}$/);
  expect(newId(" _rr_ ")).toMatch(/^rr_[0-9a-f]{32}$/);
  expect(newId("usr")).not.toBe(newId("usr"));
  expect(() => newId("__")).toThrow("Identifier prefix must be non-empty.");
});
