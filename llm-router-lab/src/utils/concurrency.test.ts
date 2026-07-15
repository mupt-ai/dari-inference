import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AsyncMutex,
  AsyncSemaphore,
  mapWithConcurrency,
  mapWithConcurrencySettled,
  minPositiveTimeoutMs,
  withTimeout,
} from "./concurrency.js";

describe("timeout helpers", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("selects the shortest positive timeout", () => {
    expect(minPositiveTimeoutMs([undefined, 10, 5])).toBe(5);
    expect(minPositiveTimeoutMs([undefined, 0, -1])).toBeUndefined();
  });

  it("skips disabled timeouts and rejects invalid finite values", async () => {
    await expect(withTimeout(Promise.resolve("ok"), undefined, "ignored")).resolves.toBe("ok");
    await expect(withTimeout(Promise.resolve("ok"), 0, "ignored")).resolves.toBe("ok");
    await expect(withTimeout(Promise.resolve("ok"), Number.POSITIVE_INFINITY, "invalid")).rejects.toThrow(
      "timeoutMs must be finite",
    );
  });

  it("returns operations that finish before their timeout", async () => {
    await expect(withTimeout(Promise.resolve(42), 100, "too slow")).resolves.toBe(42);
  });

  it("observes late operation rejections after a timeout wins the race", async () => {
    vi.useFakeTimers();
    let rejectOperation: ((error: Error) => void) | undefined;
    const operation = new Promise<string>((_resolve, reject) => {
      rejectOperation = reject;
    });

    const details = { operation: "provider call" };
    const timed = withTimeout(operation, 5, "operation timed out", details);
    const rejection = expect(timed).rejects.toMatchObject({
      name: "TimeoutError",
      message: "operation timed out after 5ms",
      timeoutMs: 5,
      details,
    });
    await vi.advanceTimersByTimeAsync(5);
    await rejection;

    rejectOperation?.(new Error("late failure"));
    await Promise.resolve();
  });
});

describe("concurrent maps", () => {
  it("preserves result order while respecting the concurrency limit", async () => {
    let active = 0;
    let maximumActive = 0;
    const results = await mapWithConcurrency([3, 1, 2], 2, async (value, index) => {
      active += 1;
      maximumActive = Math.max(maximumActive, active);
      await new Promise((resolve) => setTimeout(resolve, value));
      active -= 1;
      return `${index}:${value}`;
    });

    expect(results).toEqual(["0:3", "1:1", "2:2"]);
    expect(maximumActive).toBe(2);
  });

  it("stops scheduling deterministically after a matching result", async () => {
    const visited: number[] = [];
    const results = await mapWithConcurrency(
      [1, 2, 3],
      1,
      async (value) => {
        visited.push(value);
        return value;
      },
      { shouldStop: (value) => value === 2 },
    );

    expect(visited).toEqual([1, 2]);
    expect(results).toEqual([1, 2, undefined]);
  });

  it("throws the first worker error and rejects invalid concurrency", async () => {
    const failure = new Error("worker failed");
    await expect(
      mapWithConcurrency([1, 2], 1, async (value) => {
        if (value === 1) throw failure;
        return value;
      }),
    ).rejects.toBe(failure);
    await expect(mapWithConcurrency([], 0, async () => 1)).rejects.toThrow(
      "concurrency must be a positive integer",
    );
    await expect(mapWithConcurrency([], 1.5, async () => 1)).rejects.toThrow(
      "concurrency must be a positive integer",
    );
    await expect(mapWithConcurrency([], 1, async () => 1)).resolves.toEqual([]);
  });

  it("returns settled successes and the first settled error", async () => {
    await expect(mapWithConcurrencySettled([1, 2], 2, async (value) => value * 2)).resolves.toEqual({
      results: [2, 4],
    });

    const failure = new Error("settled worker failed");
    const settled = await mapWithConcurrencySettled([1, 2, 3], 1, async (value) => {
      if (value === 2) throw failure;
      return value * 2;
    });
    expect(settled).toEqual({ results: [2, undefined, undefined], firstError: failure });
    await expect(mapWithConcurrencySettled([], -1, async () => 1)).rejects.toThrow(
      "concurrency must be a positive integer",
    );
  });
});

describe("async locks", () => {
  it("validates semaphore permits and releases queued work", async () => {
    expect(() => new AsyncSemaphore(0)).toThrow("semaphore permits must be a positive integer");
    expect(() => new AsyncSemaphore(1.5)).toThrow("semaphore permits must be a positive integer");

    const semaphore = new AsyncSemaphore(1);
    let releaseFirst: (() => void) | undefined;
    let secondStarted = false;
    const first = semaphore.runExclusive(
      async () => await new Promise<void>((resolve) => {
        releaseFirst = resolve;
      }),
    );
    const second = semaphore.runExclusive(async () => {
      secondStarted = true;
      return "second";
    });

    await Promise.resolve();
    expect(secondStarted).toBe(false);
    releaseFirst?.();
    await first;
    await expect(second).resolves.toBe("second");
    await expect(semaphore.runExclusive(async () => "third")).resolves.toBe("third");
  });

  it("releases semaphores and mutexes when work throws", async () => {
    const semaphore = new AsyncSemaphore(1);
    await expect(
      semaphore.runExclusive(async () => {
        throw new Error("semaphore failure");
      }),
    ).rejects.toThrow("semaphore failure");
    await expect(semaphore.runExclusive(async () => "recovered")).resolves.toBe("recovered");

    const mutex = new AsyncMutex();
    await expect(
      mutex.runExclusive(async () => {
        throw new Error("mutex failure");
      }),
    ).rejects.toThrow("mutex failure");
    await expect(mutex.runExclusive(async () => "recovered")).resolves.toBe("recovered");
  });

  it("serializes mutex work in call order", async () => {
    const mutex = new AsyncMutex();
    const order: string[] = [];
    let releaseFirst: (() => void) | undefined;
    const first = mutex.runExclusive(async () => {
      order.push("first:start");
      await new Promise<void>((resolve) => {
        releaseFirst = resolve;
      });
      order.push("first:end");
    });
    const second = mutex.runExclusive(async () => {
      order.push("second");
    });

    await Promise.resolve();
    expect(order).toEqual(["first:start"]);
    releaseFirst?.();
    await Promise.all([first, second]);
    expect(order).toEqual(["first:start", "first:end", "second"]);
  });
});
