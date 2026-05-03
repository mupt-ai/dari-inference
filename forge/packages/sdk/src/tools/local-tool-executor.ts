import type { Sandbox, ToolContext, ToolDef } from "@mupt-ai/forge";
import { builtinToolSchemas } from "./builtin-tool-schemas.js";

export class LocalToolExecutor {
  private tools = new Map<string, ToolDef>();

  constructor(private sandbox: Sandbox, tools: ToolDef[] = []) {
    for (const tool of [...builtinToolSchemas, ...tools]) this.tools.set(tool.name, tool);
  }

  async run(name: string, args: unknown, sessionId: string): Promise<string> {
    const custom = this.tools.get(name);
    const ctx: ToolContext = { sessionId, sandbox: this.sandbox };
    if (custom?.execute) return custom.execute(args, ctx);
    const record = asRecord(args);
    switch (name) {
      case "read": return this.sandbox.readFile(String(record.path));
      case "write": await this.sandbox.writeFile(String(record.path), String(record.content ?? "")); return "ok";
      case "bash": return JSON.stringify(await this.sandbox.exec(String(record.command), { timeoutMs: numberOrUndefined(record.timeoutMs) }));
      case "ls": return JSON.stringify(await this.sandbox.readdir(String(record.path ?? ".")));
      case "find": return (await this.sandbox.exec(`find ${shellQuote(String(record.path ?? "."))} -type f ${record.pattern ? `-name ${shellQuote(String(record.pattern))}` : ""}`)).stdout;
      case "grep": return (await this.sandbox.exec(`grep -R ${shellQuote(String(record.pattern))} ${shellQuote(String(record.path ?? "."))}`)).stdout;
      case "edit": {
        const file = String(record.path);
        const oldText = String(record.oldText);
        const content = await this.sandbox.readFile(file);
        if (!content.includes(oldText)) throw new Error("oldText not found");
        await this.sandbox.writeFile(file, content.replace(oldText, String(record.newText ?? "")));
        return "ok";
      }
      default: throw new Error(`No local executor for tool: ${name}`);
    }
  }
}

function asRecord(value: unknown): Record<string, unknown> { return value && typeof value === "object" ? value as Record<string, unknown> : {}; }
function numberOrUndefined(value: unknown): number | undefined { return typeof value === "number" ? value : undefined; }
function shellQuote(value: string): string { return `'${value.replaceAll("'", "'\\''")}'`; }
