import { describe, expect, it, vi } from "vitest";

import { emitProgress, shortErrorMessage } from "./progress.js";
import {
  isSandboxThinkingLevel,
  normalizeSandboxThinkingLevel,
} from "./thinking.js";
import type { SandboxRunOptions } from "./types.js";

describe("GRPO runtime helpers", () => {
  it("normalizes supported thinking levels", () => {
    expect(normalizeSandboxThinkingLevel(undefined)).toBe("xhigh");
    expect(normalizeSandboxThinkingLevel("  HIGH ")).toBe("high");
    expect(isSandboxThinkingLevel("minimal")).toBe(true);
    expect(isSandboxThinkingLevel("turbo")).toBe(false);
    expect(() => normalizeSandboxThinkingLevel("turbo")).toThrow(
      "Invalid thinking level turbo",
    );
  });

  it("keeps progress observers from affecting a run", async () => {
    const event = {
      phase: "running_trajectory",
      message: "starting",
    } as const;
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

  it("extracts concise error messages", () => {
    expect(shortErrorMessage(new Error("provider failed"))).toBe("provider failed");
    expect(shortErrorMessage("\n  first line  \nsecond line")).toBe("first line");
    expect(shortErrorMessage("\n\n")).toBe("unknown error");
  });
});
