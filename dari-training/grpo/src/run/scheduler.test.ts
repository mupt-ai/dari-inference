import { describe, expect, it } from "vitest";

import { scheduleGroups } from "./scheduler.js";

// A controllable async step: resolves or rejects only when the test says so.
function deferred() {
  let resolve!: () => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<void>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

async function settle(): Promise<void> {
  for (let index = 0; index < 20; index += 1) await Promise.resolve();
}

function harness(
  overrides: { concurrency?: number; groupsPerUpdate?: number; groups?: number; maxPolicyLag?: number } = {},
) {
  const groups = Array.from({ length: overrides.groups ?? 5 }, (_, index) => `g${index + 1}`);
  const runs = new Map<string, ReturnType<typeof deferred>>();
  const updates: Array<{ groups: string[]; step: ReturnType<typeof deferred> }> = [];
  const started: string[] = [];
  let startAllowed = true;
  const done = scheduleGroups({
    queue: [...groups],
    pending: [],
    concurrency: overrides.concurrency ?? 2,
    groupsPerUpdate: overrides.groupsPerUpdate ?? 2,
    maxPolicyLag: overrides.maxPolicyLag ?? 100,
    startedGroups: 0,
    completedUpdates: 0,
    updatesEnabled: true,
    canStart: async () => startAllowed,
    runGroup: async (group) => {
      started.push(group);
      const step = deferred();
      runs.set(group, step);
      await step.promise;
    },
    update: async (batch) => {
      const step = deferred();
      updates.push({ groups: batch, step });
      await step.promise;
    },
  });
  return {
    done,
    runs,
    updates,
    started,
    stopStarting: () => {
      startAllowed = false;
    },
  };
}

describe("scheduleGroups", () => {
  it("keeps the concurrency cap and refills slots as groups finish", async () => {
    const run = harness({ concurrency: 2, groupsPerUpdate: 3 });
    await settle();
    expect(run.started).toEqual(["g1", "g2"]);
    run.runs.get("g1")!.resolve();
    await settle();
    expect(run.started).toEqual(["g1", "g2", "g3"]);
  });

  it("updates on every groupsPerUpdate finished groups while rollouts continue", async () => {
    const run = harness({ concurrency: 3, groupsPerUpdate: 2 });
    await settle();
    run.runs.get("g2")!.resolve();
    run.runs.get("g1")!.resolve();
    await settle();
    // Groups finish in any order; the update takes the earliest-started ones
    // and the freed slots are already rolling out the next groups.
    expect(run.updates.map((update) => update.groups)).toEqual([["g1", "g2"]]);
    expect(run.started).toEqual(["g1", "g2", "g3", "g4", "g5"]);

    run.runs.get("g3")!.resolve();
    run.runs.get("g4")!.resolve();
    await settle();
    // Only one update at a time: the next waits for the first to finish.
    expect(run.updates).toHaveLength(1);
    run.updates[0]!.step.resolve();
    await settle();
    expect(run.updates.map((update) => update.groups)).toEqual([["g1", "g2"], ["g3", "g4"]]);

    run.updates[1]!.step.resolve();
    run.runs.get("g5")!.resolve();
    await settle();
    // The leftover group becomes a final, smaller update.
    expect(run.updates.at(-1)!.groups).toEqual(["g5"]);
    run.updates.at(-1)!.step.resolve();
    await expect(run.done).resolves.toEqual({ stoppedEarly: false });
  });

  it("updates the earliest-started finished groups before newer ones", async () => {
    const run = harness({ concurrency: 4, groupsPerUpdate: 2, groups: 4 });
    await settle();
    run.runs.get("g4")!.resolve();
    run.runs.get("g3")!.resolve();
    await settle();
    run.updates[0]!.step.resolve();
    run.runs.get("g1")!.resolve();
    await settle();
    // g3 and g4 finished first and made the first update; g1 now outranks
    // nothing newer, so it waits for g2 rather than pairing with a later group.
    expect(run.updates.map((update) => update.groups)).toEqual([["g3", "g4"]]);
    run.runs.get("g2")!.resolve();
    await settle();
    expect(run.updates.map((update) => update.groups)).toEqual([["g3", "g4"], ["g1", "g2"]]);
  });

  it("starts no group whose update would be more than maxPolicyLag ahead", async () => {
    const run = harness({ concurrency: 10, groupsPerUpdate: 2, groups: 8, maxPolicyLag: 1 });
    await settle();
    // Lag 1 with updates of 2: only the groups for the next two updates start.
    expect(run.started).toEqual(["g1", "g2", "g3", "g4"]);
    run.runs.get("g1")!.resolve();
    run.runs.get("g2")!.resolve();
    await settle();
    expect(run.started).toHaveLength(4);
    run.updates[0]!.step.resolve();
    await settle();
    expect(run.started).toEqual(["g1", "g2", "g3", "g4", "g5", "g6"]);
  });

  it("stops starting groups when the budget says so, then flushes what finished", async () => {
    const run = harness({ concurrency: 2, groupsPerUpdate: 4, groups: 5 });
    await settle();
    run.stopStarting();
    run.runs.get("g1")!.resolve();
    run.runs.get("g2")!.resolve();
    await settle();
    expect(run.started).toEqual(["g1", "g2"]);
    expect(run.updates.map((update) => update.groups)).toEqual([["g1", "g2"]]);
    run.updates[0]!.step.resolve();
    await expect(run.done).resolves.toEqual({ stoppedEarly: true });
  });

  it("stops starting after a failure, drains running groups, then throws", async () => {
    const run = harness({ concurrency: 2, groupsPerUpdate: 1 });
    await settle();
    run.runs.get("g1")!.reject(new Error("sandbox died"));
    await settle();
    expect(run.started).toEqual(["g1", "g2"]);
    run.runs.get("g2")!.resolve();
    await expect(run.done).rejects.toThrow("sandbox died");
    // No update is sent after a failure; the resume picks the group up.
    expect(run.updates).toHaveLength(0);
  });
});
