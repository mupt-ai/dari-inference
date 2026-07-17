import { describe, expect, it, vi } from "vitest";

import {
  modelIdentity,
  sameOptionalModel,
  substitutionKey,
} from "./modelIdentity.js";
import { emitProgress, shortErrorMessage } from "./progress.js";
import {
  buildForkPlans,
  nonBestModels,
  normalizeModels,
  sampledForkTurnIndices,
  shouldSampleForkTurn,
} from "./trajectoryPlan.js";
import {
  isSandboxThinkingLevel,
  normalizeSandboxThinkingLevel,
} from "./thinking.js";
import type { SandboxRunOptions } from "./types.js";

const BEST = { provider: "openai", model: "gpt-best", thinkingLevel: "high" } as const;
const CHEAP = { provider: "fireworks", model: "cheap", thinkingLevel: "off" } as const;

describe("model and thinking helpers", () => {
  it("compares optional models and builds substitution identities", () => {
    expect(sameOptionalModel(undefined, undefined)).toBe(true);
    expect(sameOptionalModel(undefined, BEST)).toBe(false);
    expect(sameOptionalModel(BEST, undefined)).toBe(false);
    expect(sameOptionalModel(BEST, { ...BEST })).toBe(true);
    expect(substitutionKey(2, CHEAP)).toBe(`2:${modelIdentity(CHEAP)}`);
  });

  it("normalizes supported thinking levels and rejects unknown values", () => {
    expect(normalizeSandboxThinkingLevel(undefined)).toBe("xhigh");
    expect(normalizeSandboxThinkingLevel("  HIGH ")).toBe("high");
    expect(normalizeSandboxThinkingLevel("max")).toBe("max");
    expect(isSandboxThinkingLevel("minimal")).toBe(true);
    expect(isSandboxThinkingLevel("turbo")).toBe(false);
    expect(() => normalizeSandboxThinkingLevel("turbo")).toThrow(
      "Invalid thinking level turbo",
    );
  });
});

describe("fork planning helpers", () => {
  it("deduplicates models and removes the best model", () => {
    expect(normalizeModels(BEST, [CHEAP, { ...CHEAP }, BEST])).toEqual([CHEAP, BEST]);
    expect(nonBestModels([CHEAP, BEST], BEST)).toEqual([CHEAP]);
  });

  it("handles sampling boundaries and keeps percentage sampling deterministic", () => {
    const task = { environment: "swebench", taskId: "task-1" };
    const snapshots = [
      { snapshotId: "snap-0", depth: 0 },
      { snapshotId: "snap-1", depth: 1 },
    ];
    expect(sampledForkTurnIndices({ task, message: "fix", preTurnSnapshots: snapshots, samplePct: 0 })).toEqual(
      new Set(),
    );
    expect(sampledForkTurnIndices({ task, message: "fix", preTurnSnapshots: snapshots, samplePct: 100 })).toEqual(
      new Set([0, 1]),
    );
    expect(shouldSampleForkTurn({ task, message: "fix", turnIndex: 4, samplePct: 37 })).toBe(true);
    expect(shouldSampleForkTurn({ task, message: "fix", turnIndex: 4, samplePct: 1 })).toBe(false);
  });

  it("builds plans only for sampled turns", () => {
    expect(
      buildForkPlans({
        preTurnSnapshots: [
          { snapshotId: "snap-0", depth: 0 },
          { snapshotId: "snap-1", depth: 1 },
        ],
        sampledTurnIndices: new Set([1]),
        models: [CHEAP, BEST],
      }),
    ).toEqual([
      expect.objectContaining({ turnIndex: 1, parent: { snapshotId: "snap-1", depth: 1 }, model: CHEAP }),
      expect.objectContaining({ turnIndex: 1, parent: { snapshotId: "snap-1", depth: 1 }, model: BEST }),
    ]);
  });
});

describe("progress helpers", () => {
  it("allows missing, successful, and failing progress callbacks", async () => {
    const event = {
      kind: "run_started",
      phase: "setup",
      message: "Starting",
    } as unknown as Parameters<NonNullable<SandboxRunOptions["onProgress"]>>[0];
    await expect(emitProgress({} as SandboxRunOptions, event)).resolves.toBeUndefined();

    const callback = vi.fn(async () => undefined);
    await emitProgress({ onProgress: callback } as unknown as SandboxRunOptions, event);
    expect(callback).toHaveBeenCalledWith(event);

    await expect(
      emitProgress(
        {
          onProgress: async () => {
            throw new Error("observer failed");
          },
        } as unknown as SandboxRunOptions,
        event,
      ),
    ).resolves.toBeUndefined();
  });

  it("extracts short messages from errors and multiline values", () => {
    expect(shortErrorMessage(new Error("provider failed"))).toBe("provider failed");
    expect(shortErrorMessage("\n  first line  \nsecond line")).toBe("first line");
    expect(shortErrorMessage("\n\n")).toBe("unknown error");
  });
});
