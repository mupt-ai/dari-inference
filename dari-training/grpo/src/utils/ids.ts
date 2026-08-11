import { randomUUID } from "node:crypto";

export function defaultRunId(prefix = "run"): string {
  const timestamp = new Date().toISOString().replace(/[-:.]/g, "").slice(0, 15);
  return `${prefix}_${timestamp}_${randomUUID().slice(0, 8)}`;
}
