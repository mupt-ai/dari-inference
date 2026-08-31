import { expect, test } from "bun:test";

import { settleReportBarrier } from "./report_barrier";

test("report barrier exposes successful settlement as data", async () => {
  await expect(settleReportBarrier(Promise.resolve("selected"))).resolves.toEqual({
    ok: true,
  });
});

test("report barrier preserves Error identity without rejecting", async () => {
  const error = new Error("selector failed");

  await expect(settleReportBarrier(Promise.reject(error))).resolves.toEqual({
    ok: false,
    error,
  });
});

test("report barrier normalizes non-Error rejections once at its owner", async () => {
  const result = await settleReportBarrier(Promise.reject(undefined));

  expect(result.ok).toBe(false);
  if (result.ok) throw new Error("Expected a failed report barrier.");
  expect(result.error).toBeInstanceOf(Error);
  expect(result.error.message).toBe(
    "Routing report barrier rejected without an Error.",
  );
  expect(result.error.cause).toBeUndefined();
});
