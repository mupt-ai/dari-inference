import type { ModalSandboxConfig } from "../../modal/types.js";
import type { ResolvedTaskBundle, TaskBundleRuntime } from "../../tasks/bundle.js";
import type { SwebenchTaskRow } from "./swebench_rows.js";
import { resolveOfficialSwebenchDockerImage } from "./swebench_setup.js";

export interface ResolvedTaskSetup {
  setupCommands: string[];
  modal: ModalSandboxConfig;
}

export function preparedBundleMatchesTaskSetup(bundle: ResolvedTaskBundle, taskSetup: ResolvedTaskSetup): boolean {
  return runtimeConfigsEqual(bundle.runtime, runtimeConfigFromTaskSetup(taskSetup));
}

export function resolveTaskSetup(
  row: SwebenchTaskRow,
  modal: ModalSandboxConfig,
): ResolvedTaskSetup {
  const resolved = resolveOfficialSwebenchDockerImage(row, modal.workdir);
  const taskModal = { ...modal, baseImage: resolved.dockerImage, workdir: resolved.workdir };
  return {
    setupCommands: [],
    modal: taskModal,
  };
}

function runtimeConfigFromTaskSetup(taskSetup: ResolvedTaskSetup): TaskBundleRuntime {
  return {
    image: taskSetup.modal.baseImage,
    workdir: taskSetup.modal.workdir,
  };
}

function runtimeConfigsEqual(left: TaskBundleRuntime, right: TaskBundleRuntime): boolean {
  return left.image === right.image && left.workdir === right.workdir;
}
