export interface StopAfterResultOptions<R> {
  shouldStop?: ((result: R) => boolean) | undefined;
}

export class TimeoutError extends Error {
  readonly timeoutMs: number;
  readonly details: Record<string, unknown> | undefined;

  constructor(message: string, timeoutMs: number, details?: Record<string, unknown> | undefined) {
    super(message);
    this.name = "TimeoutError";
    this.timeoutMs = timeoutMs;
    this.details = details;
  }
}

export async function withTimeout<T>(
  operation: PromiseLike<T>,
  timeoutMs: number | undefined,
  message: string,
  details?: Record<string, unknown> | undefined,
): Promise<T> {
  if (timeoutMs === undefined || timeoutMs <= 0) return await operation;
  if (!Number.isFinite(timeoutMs)) throw new Error("timeoutMs must be finite when provided");

  const guardedOperation = Promise.resolve(operation);
  guardedOperation.catch(() => undefined);

  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(new TimeoutError(`${message} after ${timeoutMs}ms`, timeoutMs, details));
    }, timeoutMs);
  });

  try {
    return await Promise.race([guardedOperation, timeout]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

export function minPositiveTimeoutMs(values: Array<number | undefined>): number | undefined {
  const defined = values.filter((value): value is number => value !== undefined && value > 0);
  if (defined.length === 0) return undefined;
  return Math.min(...defined);
}

export async function mapWithConcurrency<T, R>(
  items: readonly T[],
  concurrency: number,
  worker: (item: T, index: number) => Promise<R>,
  options: StopAfterResultOptions<R> = {},
): Promise<Array<R | undefined>> {
  assertPositiveConcurrency(concurrency);

  const results: Array<R | undefined> = new Array(items.length);
  let nextIndex = 0;
  let stopScheduling = false;
  let firstError: unknown;

  const runWorker = async (): Promise<void> => {
    while (!stopScheduling) {
      const index = nextIndex;
      nextIndex += 1;
      if (index >= items.length) return;

      try {
        const result = await worker(items[index]!, index);
        results[index] = result;
        if (options.shouldStop?.(result)) stopScheduling = true;
      } catch (error) {
        firstError ??= error;
        stopScheduling = true;
      }
    }
  };

  await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, () => runWorker()));
  if (firstError !== undefined) throw firstError;
  return results;
}

export async function mapWithConcurrencySettled<T, R>(
  items: readonly T[],
  concurrency: number,
  worker: (item: T, index: number) => Promise<R>,
): Promise<{ results: Array<R | undefined>; firstError?: unknown }> {
  assertPositiveConcurrency(concurrency);

  const results: Array<R | undefined> = new Array(items.length);
  let nextIndex = 0;
  let stopScheduling = false;
  let firstError: unknown;

  const runWorker = async (): Promise<void> => {
    while (!stopScheduling) {
      const index = nextIndex;
      nextIndex += 1;
      if (index >= items.length) return;
      try {
        results[index] = await worker(items[index]!, index);
      } catch (error) {
        firstError ??= error;
        stopScheduling = true;
      }
    }
  };

  await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, () => runWorker()));
  return firstError === undefined ? { results } : { results, firstError };
}

export class AsyncSemaphore {
  private available: number;
  private readonly waiters: Array<() => void> = [];

  constructor(permits: number) {
    if (!Number.isInteger(permits) || permits <= 0) throw new Error("semaphore permits must be a positive integer");
    this.available = permits;
  }

  async runExclusive<T>(fn: () => Promise<T>): Promise<T> {
    await this.acquire();
    try {
      return await fn();
    } finally {
      this.release();
    }
  }

  private async acquire(): Promise<void> {
    if (this.available > 0) {
      this.available -= 1;
      return;
    }
    await new Promise<void>((resolve) => {
      this.waiters.push(resolve);
    });
  }

  private release(): void {
    const next = this.waiters.shift();
    if (next !== undefined) {
      next();
      return;
    }
    this.available += 1;
  }
}

export class AsyncMutex {
  private tail: Promise<void> = Promise.resolve();

  async runExclusive<T>(fn: () => Promise<T>): Promise<T> {
    const previous = this.tail;
    let release: () => void = () => undefined;
    this.tail = new Promise((resolve) => {
      release = resolve;
    });
    await previous;
    try {
      return await fn();
    } finally {
      release();
    }
  }
}

function assertPositiveConcurrency(concurrency: number): void {
  if (!Number.isInteger(concurrency) || concurrency <= 0) throw new Error("concurrency must be a positive integer");
}
