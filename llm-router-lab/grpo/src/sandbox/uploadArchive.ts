export function buildUploadTarArgs(archivePath: string, workingDir: string, uploadExcludes: readonly string[]): string[] {
  return ["-czf", archivePath, ...uploadExcludes.map((pattern) => `--exclude=${pattern}`), "-C", workingDir, "."];
}

export function uploadArchiveEnvironment(env: NodeJS.ProcessEnv = process.env): NodeJS.ProcessEnv {
  return { ...env, COPYFILE_DISABLE: "1" };
}
