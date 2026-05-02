import { spawn } from "node:child_process";
import { mkdir, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import type { ExecOptions, FileStat, Sandbox, ShellResult } from "@mupt-ai/forge";

export class LocalSandbox implements Sandbox {
  cwd: string;

  constructor(cwd = process.cwd()) {
    this.cwd = path.resolve(cwd);
  }

  resolvePath(input: string): string {
    const resolved = path.resolve(this.cwd, input);
    if (!resolved.startsWith(this.cwd)) throw new Error(`Path escapes sandbox: ${input}`);
    return resolved;
  }

  async exec(command: string, options: ExecOptions = {}): Promise<ShellResult> {
    return new Promise((resolve) => {
      const child = spawn(command, { cwd: options.cwd ? this.resolvePath(options.cwd) : this.cwd, env: { ...process.env, ...options.env }, shell: true });
      let stdout = "";
      let stderr = "";
      const timer = options.timeoutMs ? setTimeout(() => child.kill("SIGTERM"), options.timeoutMs) : undefined;
      child.stdout.on("data", (chunk) => { stdout += chunk; });
      child.stderr.on("data", (chunk) => { stderr += chunk; });
      child.on("close", (code) => {
        if (timer) clearTimeout(timer);
        resolve({ stdout, stderr, exitCode: code ?? 1 });
      });
    });
  }

  readFile(file: string): Promise<string> { return readFile(this.resolvePath(file), "utf8"); }
  writeFile(file: string, content: string | Uint8Array): Promise<void> { return writeFile(this.resolvePath(file), content); }
  async stat(file: string): Promise<FileStat> {
    const full = this.resolvePath(file);
    const s = await stat(full);
    return { path: file, isFile: s.isFile(), isDirectory: s.isDirectory(), size: s.size, mtimeMs: s.mtimeMs };
  }
  readdir(dir: string): Promise<string[]> { return readdir(this.resolvePath(dir)); }
  async exists(file: string): Promise<boolean> { try { await stat(this.resolvePath(file)); return true; } catch { return false; } }
  mkdir(dir: string, options?: { recursive?: boolean }): Promise<void> { return mkdir(this.resolvePath(dir), options).then(() => undefined); }
  rm(file: string, options?: { recursive?: boolean; force?: boolean }): Promise<void> { return rm(this.resolvePath(file), options); }
  async cleanup(): Promise<void> {}
}
