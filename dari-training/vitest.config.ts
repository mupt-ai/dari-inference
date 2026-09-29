import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["grpo/src/**/*.test.ts"],
    exclude: ["dist/**", "node_modules/**"],
    coverage: {
      provider: "v8",
      reporter: ["text", "json-summary"],
      include: ["grpo/src/**/*.ts"],
      exclude: [
        "grpo/src/**/*.test.ts",
        "grpo/src/types.ts",
        "grpo/src/adapters/**",
        "grpo/src/cli/**",
        "grpo/src/run/**",
        "grpo/src/modal/**",
        "grpo/src/e2b/**",
        "grpo/src/sandbox/**",
        "grpo/src/agent/piAgentRunner.ts",
        "grpo/src/agent/rootSnapshot.ts",
        "grpo/src/agent/trajectoryFinalize.ts",
        "grpo/src/agent/trajectoryRunner.ts",
        "grpo/src/agent/trajectoryTurn.ts",
        "grpo/src/agent/snapshotProgress.ts",
        "grpo/src/orchestration/groupArtifacts.ts",
        "grpo/src/orchestration/groupPolicyUpdate.ts",
        "grpo/src/orchestration/groupRunner.ts",
        "grpo/src/orchestration/policyClient.ts",
        "grpo/src/orchestration/policyProtocol.ts",
        "grpo/src/utils/progressLogger.ts",
      ],
      thresholds: {
        statements: 90,
        branches: 90,
        functions: 90,
        lines: 90,
      },
    },
  },
});
