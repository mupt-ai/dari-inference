import { afterEach, describe, expect, it, vi } from "vitest";
import { minPositiveTimeoutMs, TimeoutError, withTimeout } from "./concurrency.js";

describe("timeout helpers", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("selects the shortest positive timeout", () => {
    expect(minPositiveTimeoutMs([undefined, 10, 5])).toBe(5);
    expect(minPositiveTimeoutMs([undefined, 0, -1])).toBeUndefined();
  });

  it("observes late operation rejections after a timeout wins the race", async () => {
    vi.useFakeTimers();
    let rejectOperation: ((error: Error) => void) | undefined;
    const operation = new Promise<string>((_resolve, reject) => {
      rejectOperation = reject;
    });

    const timed = withTimeout(operation, 5, "operation timed out");
    const rejection = expect(timed).rejects.toBeInstanceOf(TimeoutError);
    await vi.advanceTimersByTimeAsync(5);
    await rejection;

    rejectOperation?.(new Error("late failure"));
    await Promise.resolve();
  });
});
