#!/usr/bin/env node
import { parseArgs, flagString } from "./args.js";
import { buildCommand } from "./commands/build.js";
import { devCommand } from "./commands/dev.js";
import { initCommand } from "./commands/init.js";
import { runCommand } from "./commands/run.js";

async function main(): Promise<void> {
  const args = parseArgs(process.argv.slice(2));
  const cwd = flagString(args.flags, "cwd") ?? process.cwd();
  switch (args.command) {
    case "init": await initCommand(args.positionals[0] ?? cwd); break;
    case "dev": await devCommand({ projectDir: cwd, message: flagString(args.flags, "message"), sessionId: flagString(args.flags, "session") }); break;
    case "run": await runCommand({ projectDir: cwd, message: flagString(args.flags, "message"), sessionId: flagString(args.flags, "session") }); break;
    case "build": await buildCommand(cwd); break;
    case undefined:
    case "help":
    case "--help":
      console.log(`Forge\n\nCommands:\n  forge init [dir]\n  forge dev [--message text]\n  forge run [--message text]\n  forge build\n`);
      break;
    default: throw new Error(`Unknown command: ${args.command}`);
  }
}

main().catch((error) => { console.error(error instanceof Error ? error.message : error); process.exitCode = 1; });
