import { spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { mkdir, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import type { ExecOptions, FileStat, Sandbox, ShellResult } from "@mupt-ai/forge";

const WORKSPACE = "/workspace";

export class LocalSandbox implements Sandbox {
  readonly cwd = WORKSPACE;
  private readonly hostRoot: string;

  constructor(hostRoot = process.cwd()) {
    this.hostRoot = realpathSync(path.resolve(hostRoot));
  }

  resolvePath(input: string): string {
    if (path.isAbsolute(input)) {
      const normalized = path.posix.normalize(input);
      if (normalized === WORKSPACE) return this.hostRoot;
      if (!normalized.startsWith(`${WORKSPACE}/`)) throw new Error(`Path escapes sandbox: ${input}`);
      return this.resolveHostPath(normalized.slice(WORKSPACE.length + 1));
    }
    return this.resolveHostPath(input);
  }

  async exec(command: string, options: ExecOptions = {}): Promise<ShellResult> {
    return new Promise((resolve) => {
      const child = spawn(this.toHostCommand(command), {
        cwd: options.cwd ? this.resolvePath(options.cwd) : this.hostRoot,
        env: { ...process.env, ...options.env },
        shell: true,
      });
      let stdout = "";
      let stderr = "";
      const timer = options.timeoutMs ? setTimeout(() => child.kill("SIGTERM"), options.timeoutMs) : undefined;
      child.stdout.on("data", (chunk) => { stdout += chunk; });
      child.stderr.on("data", (chunk) => { stderr += chunk; });
      child.on("close", (code) => {
        if (timer) clearTimeout(timer);
        resolve({ stdout: this.toSandboxOutput(stdout), stderr: this.toSandboxOutput(stderr), exitCode: code ?? 1 });
      });
    });
  }

  readFile(file: string): Promise<string> { return readFile(this.resolvePath(file), "utf8"); }
  writeFile(file: string, content: string | Uint8Array): Promise<void> { return writeFile(this.resolvePath(file), content); }
  async stat(file: string): Promise<FileStat> {
    const full = this.resolvePath(file);
    const s = await stat(full);
    return { path: this.toSandboxPath(full), isFile: s.isFile(), isDirectory: s.isDirectory(), size: s.size, mtimeMs: s.mtimeMs };
  }
  readdir(dir: string): Promise<string[]> { return readdir(this.resolvePath(dir)); }
  async exists(file: string): Promise<boolean> { try { await stat(this.resolvePath(file)); return true; } catch { return false; } }
  mkdir(dir: string, options?: { recursive?: boolean }): Promise<void> { return mkdir(this.resolvePath(dir), options).then(() => undefined); }
  rm(file: string, options?: { recursive?: boolean; force?: boolean }): Promise<void> { return rm(this.resolvePath(file), options); }
  async cleanup(): Promise<void> {}

  private resolveHostPath(input: string): string {
    const resolved = path.resolve(this.hostRoot, input);
    if (resolved !== this.hostRoot && !resolved.startsWith(`${this.hostRoot}${path.sep}`)) throw new Error(`Path escapes sandbox: ${input}`);
    return resolved;
  }

  private toHostCommand(command: string): string {
    return command.replaceAll(WORKSPACE, this.hostRoot);
  }

  private toSandboxOutput(output: string): string {
    return output.replaceAll(this.hostRoot, WORKSPACE);
  }

  private toSandboxPath(hostPath: string): string {
    if (hostPath === this.hostRoot) return WORKSPACE;
    if (hostPath.startsWith(`${this.hostRoot}${path.sep}`)) return `${WORKSPACE}/${path.relative(this.hostRoot, hostPath).split(path.sep).join("/")}`;
    return hostPath;
  }
}
