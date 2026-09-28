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
}
