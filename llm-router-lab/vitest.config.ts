import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["src/**/*.test.ts"],
    exclude: ["dist/**", "node_modules/**"],
    coverage: {
      provider: "v8",
      reporter: ["text", "json-summary"],
      include: ["src/**/*.ts"],
      exclude: [
        "src/**/*.test.ts",
        "src/index.ts",
        "src/types.ts",
        "src/adapters/**",
        "src/cli/**",
        "src/modal/**",
        "src/sandbox/**",
        // Provider, sandbox, and trajectory lifecycle boundaries are exercised
        // by integration tests; core state and policy helpers remain gated.
        "src/agent/baselineRun.ts",
        "src/agent/collectShared.ts",
        "src/agent/forkRun.ts",
        "src/agent/piAgentRunner.ts",
        "src/agent/rootSnapshot.ts",
        "src/agent/trajectoryFinalize.ts",
        "src/agent/trajectoryResume.ts",
        "src/agent/trajectoryRunner.ts",
        "src/agent/trajectoryTurn.ts",
        "src/agent/treeProgress.ts",
        "src/utils/progressLogger.ts",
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
