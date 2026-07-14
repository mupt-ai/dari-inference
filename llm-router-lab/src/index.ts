// Public library surface. The documented integration points are
// collectSandboxBaseline / collectSandboxForks with a custom
// TreeSearchSandboxManager; the Modal entrypoints are thin provider bindings
// on top of them.
export * from "./types.js";
export * from "./models/modelRegistry.js";
export * from "./agent/types.js";
export * from "./agent/thinking.js";
export { collectSandboxBaseline, BASELINE_PATH_ID } from "./agent/baselineRun.js";
export { collectSandboxForks } from "./agent/forkRun.js";
export { buildDecisionRecords, decisionLabel, branchPathId, decisionId } from "./agent/decisions.js";
export type { SandboxCollectRuntime } from "./agent/collectShared.js";
export type {
  SandboxHandle,
  TreeSearchSandboxManager,
} from "./sandbox/runtime.js";
export { SANDBOX_PROVIDERS, isSandboxProvider, parseSandboxProvider, type SandboxProvider } from "./sandbox/providers.js";
export { collectModalBaseline, collectModalForks, type ModalCollectRuntime } from "./modal/collect.js";
export * from "./modal/types.js";
export * from "./tasks/bundle.js";
