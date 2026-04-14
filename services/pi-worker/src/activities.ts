import { buildSnapshotStore } from "./snapshot_store.ts";
import type { Settings } from "./settings.ts";
import { createPiKernelActivities } from "./pi_kernel.ts";

export function buildActivities(settings: Settings) {
	const snapshotStore = buildSnapshotStore(settings);
	return createPiKernelActivities(snapshotStore);
}
