import { Sentry } from "../sentry.ts";
import type { Settings } from "../settings.ts";
import { buildSnapshotStore } from "../snapshot_store.ts";

import { initializeWorkflowState } from "./activities/initialize.ts";
import { stepWorkflowState } from "./activities/step.ts";

export function buildPiActivities(settings: Settings) {
	const snapshotStore = buildSnapshotStore(settings);
	return {
		pi_loop_initialize: async (request: unknown) =>
			traced("pi_loop_initialize", () =>
				initializeWorkflowState(request, snapshotStore),
			),
		pi_loop_step: async (request: unknown) =>
			traced("pi_loop_step", () =>
				stepWorkflowState(request, snapshotStore),
			),
	};
}

async function traced<T>(name: string, fn: () => Promise<T>): Promise<T> {
	return Sentry.startSpan(
		{ op: "temporal.activity", name },
		async () => {
			try {
				return await fn();
			} catch (error) {
				Sentry.captureException(error, {
					tags: { "temporal.activity_type": name },
				});
				throw error;
			}
		},
	);
}
