export interface ModalSandboxConfig {
  appName: string;
  baseImage: string;
  environment?: string | undefined;
  timeoutMs?: number | undefined;
  idleTimeoutMs?: number | undefined;
  workdir: string;
  // Reserved CPU cores and memory; Modal's defaults when absent.
  cpu?: number | undefined;
  memoryMiB?: number | undefined;
  // Sandbox ports Modal tunnels out over TLS.
  encryptedPorts?: number[] | undefined;
  snapshotTtlMs?: number | null | undefined;
  // E2B: a template already built for the task, started as is instead of
  // building one from baseImage.
  template?: string | undefined;
  // E2B: the image's runtime environment, which E2B templates do not keep.
  env?: Record<string, string> | undefined;
}
