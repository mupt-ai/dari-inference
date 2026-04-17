import type { Settings } from "../settings.ts";
import { buildSnapshotStore } from "../snapshot_store.ts";

import { initializeWorkflowState } from "./activities/initialize.ts";
import { stepWorkflowState } from "./activities/step.ts";
import type { PiWorkflowKernelInitializeRequest } from "./internal.ts";

export function buildPiActivities(settings: Settings) {
	const snapshotStore = buildSnapshotStore(settings);
	return {
		pi_initialize_workflow_state: async (
			request: PiWorkflowKernelInitializeRequest,
		) => initializeWorkflowState(request, snapshotStore),
		pi_step_workflow_state: async (request: any) =>
			stepWorkflowState(request, snapshotStore),
	};
}
