const pendingTelemetry = new Set<Promise<unknown>>();

export type BackgroundTelemetryDrainResult = {
  remainingTaskCount: number;
};

export function trackBackgroundTelemetry(task: Promise<unknown>): void {
  pendingTelemetry.add(task);
  void task.then(
    () => pendingTelemetry.delete(task),
    () => pendingTelemetry.delete(task),
  );
}

export async function drainBackgroundTelemetry(): Promise<void> {
  while (pendingTelemetry.size > 0) {
    await Promise.allSettled([...pendingTelemetry]);
  }
}

export async function drainBackgroundTelemetryUntil(
  deadlineAtMs: number,
): Promise<BackgroundTelemetryDrainResult> {
  if (!Number.isFinite(deadlineAtMs)) return drainResult();
  return drainBackgroundTelemetryFor(deadlineAtMs - Date.now());
}

export async function drainBackgroundTelemetryFor(
  timeoutMs: number,
): Promise<BackgroundTelemetryDrainResult> {
  if (!Number.isFinite(timeoutMs)) return drainResult();
  const remainingMs = Math.max(0, timeoutMs);
  let timeout: ReturnType<typeof setTimeout> | undefined;
  let expired = remainingMs <= 0;
  const deadline = new Promise<void>((resolve) => {
    if (expired) {
      resolve();
      return;
    }
    timeout = setTimeout(() => {
      expired = true;
      resolve();
    }, remainingMs);
  });

  try {
    while (pendingTelemetry.size > 0 && !expired) {
      await Promise.race([
        Promise.allSettled([...pendingTelemetry]),
        deadline,
      ]);
    }
  } finally {
    if (timeout !== undefined) clearTimeout(timeout);
  }

  return drainResult();
}

function drainResult(): BackgroundTelemetryDrainResult {
  return { remainingTaskCount: pendingTelemetry.size };
}
