import { realpathSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

// Node realpaths the entry module for import.meta.url but leaves process.argv[1]
// as typed, so a bin shim symlink (node_modules/.bin/*) only matches after
// resolving argv[1] to its real path.
export function isMainModule(moduleUrl: string): boolean {
  const argvPath = process.argv[1];
  if (argvPath === undefined) return false;
  let scriptPath = resolve(argvPath);
  try {
    scriptPath = realpathSync(scriptPath);
  } catch {
    // Fall back to the lexically resolved path when the file cannot be stat'd.
  }
  return fileURLToPath(moduleUrl) === scriptPath;
}
