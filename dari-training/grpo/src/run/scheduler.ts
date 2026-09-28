// Streaming group scheduler. Keeps up to `concurrency` groups running,
// starting the next queued group whenever one finishes, and hands every
// `groupsPerUpdate` finished groups to one update. At most one update runs at
// a time, and groups keep running while it does; whatever is left over when
// the queue drains becomes a final, smaller update. Updates take the
// earliest-started finished groups first: those sampled from the oldest
// policy, which would otherwise fall behind the lag while newer groups
// that happened to finish sooner jump ahead.
//
// Starts are also bounded by staleness: the i-th group started lands in about
// update floor(i / groupsPerUpdate), so a group may start only while that
// update is at most `maxPolicyLag` updates ahead of the ones completed. Without
// this gate a deep pipeline samples most groups from a policy the update then
// discards as stale.
export async function scheduleGroups<T>(args: {
  queue: T[];
  // Finished groups not yet consumed by an update, earliest-started first.
  pending: T[];
  concurrency: number;
  groupsPerUpdate: number;
  maxPolicyLag: number;
  // Groups started and updates completed before this call, on resume.
  startedGroups: number;
  completedUpdates: number;
  updatesEnabled: boolean;
  // False stops starting new groups; running ones still finish.
  canStart: (running: number) => Promise<boolean>;
  runGroup: (group: T) => Promise<void>;
  update: (groups: T[]) => Promise<void>;
}): Promise<{ stoppedEarly: boolean }> {
  const running = new Set<Promise<void>>();
  let update: Promise<void> | undefined;
  let failure: { error: unknown } | undefined;
  let stopped = false;
  let started = args.startedGroups;
  const startOrder = new Map<T, number>();
  const finish = (group: T) => {
    // Groups finished before this call started before anything started here.
    const order = (item: T) => startOrder.get(item) ?? -1;
    const at = args.pending.findIndex((other) => order(other) > order(group));
    if (at === -1) args.pending.push(group);
    else args.pending.splice(at, 0, group);
  };
  let completedUpdates = args.completedUpdates;
  const withinLag = () =>
    !args.updatesEnabled ||
    started < (completedUpdates + args.maxPolicyLag + 1) * args.groupsPerUpdate;
  const track = (promise: Promise<void>, onDone: () => void): Promise<void> => {
    const tracked: Promise<void> = promise
      .then(onDone, (error: unknown) => {
        failure ??= { error };
      })
      .finally(() => running.delete(tracked));
    return tracked;
  };

  for (;;) {
    while (
      failure === undefined &&
      !stopped &&
      running.size < args.concurrency &&
      args.queue.length > 0 &&
      withinLag()
    ) {
      if (!(await args.canStart(running.size))) {
        stopped = true;
        break;
      }
      const group = args.queue.shift()!;
      startOrder.set(group, started);
      started += 1;
      running.add(track(args.runGroup(group), () => finish(group)));
    }
    const drained =
      running.size === 0 && (args.queue.length === 0 || stopped || !withinLag());
    if (
      args.updatesEnabled &&
      failure === undefined &&
      update === undefined &&
      (args.pending.length >= args.groupsPerUpdate || (drained && args.pending.length > 0))
    ) {
      const batch = args.pending.splice(0, args.groupsPerUpdate);
      const current: Promise<void> = args.update(batch)
        .then(() => {
          completedUpdates += 1;
        })
        .catch((error: unknown) => {
          failure ??= { error };
        })
        .finally(() => {
          if (update === current) update = undefined;
        });
      update = current;
    }
    if (running.size === 0 && update === undefined) break;
    await Promise.race([...running, ...(update === undefined ? [] : [update])]);
  }
  if (failure !== undefined) throw failure.error;
  return { stoppedEarly: stopped && args.queue.length > 0 };
}
