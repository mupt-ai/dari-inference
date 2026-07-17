import { booleanFlag, numberFlag, stringFlag, stringListFlag, stringValueFlag } from "./args.js";
import { collectModalBaseline, collectModalForks } from "../modal/collect.js";
import type { ModalBaselineOptions, ModalForkOptions, ModalSandboxConfig } from "../modal/types.js";
import type { TaskBundleRuntime } from "../tasks/bundle.js";
import type { SandboxBaselineResult, SandboxForkResult } from "../agent/types.js";
import { DEFAULT_MODAL_APP, DEFAULT_MODAL_IMAGE } from "../modal/defaults.js";
import { DEFAULT_SANDBOX_SESSION_TIMEOUT_MS, DEFAULT_UPLOAD_EXCLUDES } from "../sandbox/defaults.js";
import { parseSandboxProvider, type SandboxProvider } from "../sandbox/providers.js";
import { resolveUploadExcludes } from "../sandbox/uploadExcludes.js";

export type { SandboxProvider } from "../sandbox/providers.js";

export interface ProviderBaselineOptions {
  modal: ModalBaselineOptions;
}

export interface ProviderForkOptions {
  modal: ModalForkOptions;
}

export async function collectProviderBaseline(provider: SandboxProvider, options: ProviderBaselineOptions): Promise<SandboxBaselineResult> {
  switch (provider) {
    case "modal":
      return await collectModalBaseline(options.modal);
  }
  return assertNever(provider);
}

export async function collectProviderForks(provider: SandboxProvider, options: ProviderForkOptions): Promise<SandboxForkResult> {
  switch (provider) {
    case "modal":
      return await collectModalForks(options.modal);
  }
  return assertNever(provider);
}

export function sandboxProviderForFlags(flags: Record<string, string | boolean | string[]>): SandboxProvider {
  return parseSandboxProvider(stringValueFlag(flags, "sandbox-provider"));
}

export function modalConfigForFlags(
  flags: Record<string, string | boolean | string[]>,
  workdir: string,
  bundleRuntime?: TaskBundleRuntime | undefined,
): ModalSandboxConfig {
  const snapshotTtlOverride = ttlFlag(flags, "snapshot-ttl-ms");
  return {
    appName: stringValueFlag(flags, "modal-app") ?? DEFAULT_MODAL_APP,
    baseImage: stringValueFlag(flags, "modal-image") ?? bundleRuntime?.image ?? DEFAULT_MODAL_IMAGE,
    environment: stringValueFlag(flags, "modal-environment"),
    timeoutMs: numberFlag(flags, "modal-timeout-ms") ?? DEFAULT_SANDBOX_SESSION_TIMEOUT_MS,
    idleTimeoutMs: numberFlag(flags, "modal-idle-timeout-ms"),
    workdir,
    snapshotTtlMs: snapshotTtlOverride === undefined ? null : snapshotTtlOverride,
  };
}

export function uploadExcludesForFlags(flags: Record<string, string | boolean | string[]>, bundleUploadExcludes: string[]): string[] {
  const cliUploadExcludes = stringListFlag(flags, "upload-exclude");
  return resolveUploadExcludes(
    booleanFlag(flags, "no-default-upload-excludes")
      ? [...bundleUploadExcludes, ...cliUploadExcludes]
      : [...DEFAULT_UPLOAD_EXCLUDES, ...bundleUploadExcludes, ...cliUploadExcludes],
  );
}

function assertNever(value: never): never {
  throw new Error(`Unsupported sandbox provider: ${String(value)}`);
}

export function ttlFlag(flags: Record<string, string | boolean | string[]>, name: string): number | null | undefined {
  const value = stringFlag(flags, name);
  if (value === undefined) return undefined;
  if (["none", "null", "never"].includes(value.toLowerCase())) return null;
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) throw new Error(`--${name} must be a number of milliseconds, or one of: none, null, never`);
  return parsed;
}
