import type { ModalSandboxConfig } from "../../modal/types.js";
import type { ResolvedTaskBundle, TaskBundleRuntime } from "../../tasks/bundle.js";
import type { JsonObject } from "../../types.js";
import { hashJson } from "../../utils/hash.js";
import type { SandboxProvider, SetupPlan } from "./flags.js";
import type { SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";
import { resolveOfficialSwebenchDockerImage } from "../../adapters/swebench/swebench_setup.js";

export interface ResolvedTaskSetup {
  sandboxProvider: SandboxProvider;
  setupCommands: string[];
  modal: ModalSandboxConfig;
}

export function runtimeConfigFromBundle(bundle: ResolvedTaskBundle): TaskBundleRuntime {
  return bundle.runtime;
}

export function preparedBundleMatchesTaskSetup(bundle: ResolvedTaskBundle, taskSetup: ResolvedTaskSetup): boolean {
  return runtimeConfigsEqual(runtimeConfigFromBundle(bundle), runtimeConfigFromTaskSetup(taskSetup)) && stringArraysEqual(taskSetup.setupCommands, []);
}

export function resolveTaskSetup(
  row: SwebenchTaskRow,
  modal: ModalSandboxConfig,
  sandboxProvider: SandboxProvider = "modal",
): ResolvedTaskSetup {
  const resolved = resolveOfficialSwebenchDockerImage(row, modal.workdir);
  const taskModal = { ...modal, baseImage: resolved.dockerImage, workdir: resolved.workdir };
  return {
    sandboxProvider,
    setupCommands: [],
    modal: taskModal,
  };
}

export function setupFingerprintForTaskSetup(taskSetup: ResolvedTaskSetup): string {
  return hashJson({
    sandboxProvider: taskSetup.sandboxProvider,
    setupCommands: taskSetup.setupCommands,
    sandbox: { provider: "modal", modal: taskSetup.modal },
  });
}

export function batchSetupMetadata(setupPlan: SetupPlan): JsonObject {
  return {
    mode: setupPlan.mode,
    setupCommandCount: 0,
    defaultSource: "official SWE-bench prebuilt Docker Hub instance images derived from instance_id",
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

function stringArraysEqual(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}
