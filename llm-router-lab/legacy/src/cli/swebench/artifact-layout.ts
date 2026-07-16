export function swebenchArtifactLayout(options: { runId: string }): Record<string, unknown> {
  const taskResultPrefix = "tasks/<instance-id>/result";
  return {
    runId: options.runId,
    localRunRoot: ".",
    localResultPathTemplate: taskResultPrefix,
    contextPathTemplate: `${taskResultPrefix}/contexts/<path-id>/turn-<nnn>.json.gz`,
    turnsPathTemplate: `${taskResultPrefix}/turns.jsonl`,
    decisionsPathTemplate: `${taskResultPrefix}/decisions.jsonl`,
    contextReferenceFields: ["contextPath", "contextArtifactPath"],
  };
}
