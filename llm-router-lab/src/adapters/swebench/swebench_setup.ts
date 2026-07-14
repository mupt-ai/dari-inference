import type { JsonObject } from "../../types.js";
import { requiredRowString, type SwebenchTaskRow } from "./swebench_rows.js";

export const OFFICIAL_SWEBENCH_INSTANCE_WORKDIR = "/testbed";

export interface SwebenchDockerImageResolution {
  mode: "official_swebench_image";
  repo: string;
  version: string;
  instanceId: string;
  dockerImage: string;
  workdir: string;
  setupCommands: [];
  metadata: JsonObject;
}

export function resolveOfficialSwebenchDockerImage(
  row: SwebenchTaskRow,
  workdirInSandbox = OFFICIAL_SWEBENCH_INSTANCE_WORKDIR,
): SwebenchDockerImageResolution {
  const instanceId = requiredRowString(row, "instance_id");
  const repo = requiredRowString(row, "repo");
  const version = requiredRowString(row, "version");
  const dockerImage = officialSwebenchDockerImageForInstanceId(instanceId);
  return {
    mode: "official_swebench_image",
    repo,
    version,
    instanceId,
    dockerImage,
    workdir: workdirInSandbox,
    setupCommands: [],
    metadata: {
      mode: "official_swebench_image",
      bridge: "official_swebench_docker_image",
      source: {
        kind: "public_swebench_instance_image",
        registry: "Docker Hub",
        namespace: "swebench",
        imagePattern: "swebench/sweb.eval.x86_64.<repo>_1776_<instance>:latest",
      },
      instanceId,
      repo,
      version,
      dockerImage,
      workdir: workdirInSandbox,
      setupCommandCount: 0,
      installCommand: null,
    },
  };
}

export function officialSwebenchDockerImageForInstanceId(instanceId: string): string {
  const parts = instanceId.split("__");
  if (parts.length !== 2 || parts[0] === "" || parts[1] === "") {
    throw new Error(`Cannot derive official SWE-bench Docker image from invalid instance_id ${instanceId}`);
  }
  return `swebench/sweb.eval.x86_64.${parts[0]}_1776_${parts[1]}:latest`.toLowerCase();
}

export function summarizeSwebenchSetupMetadata(metadata: JsonObject): JsonObject {
  return {
    mode: metadata.mode ?? null,
    repo: metadata.repo ?? null,
    version: metadata.version ?? null,
    dockerImage: metadata.dockerImage ?? null,
    workdir: metadata.workdir ?? null,
    setupCommandCount: metadata.setupCommandCount ?? null,
    source: metadata.source ?? null,
  };
}
