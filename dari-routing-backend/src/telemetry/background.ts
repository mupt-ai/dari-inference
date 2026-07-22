const pendingTelemetry = new Set<Promise<unknown>>();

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
