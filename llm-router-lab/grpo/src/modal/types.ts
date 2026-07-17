export interface ModalSandboxConfig {
  appName: string;
  baseImage: string;
  environment?: string | undefined;
  timeoutMs?: number | undefined;
  idleTimeoutMs?: number | undefined;
  workdir: string;
  snapshotTtlMs?: number | null | undefined;
}
