import type { EvalSourceKind } from "@/lib/auth";

export function formatEvalSourceKind(sourceKind: EvalSourceKind): string {
  return sourceKind === "dari_curated" ? "Public" : "Uploaded";
}
