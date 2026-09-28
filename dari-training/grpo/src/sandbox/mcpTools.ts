// MCP servers running inside the task sandbox, exposed to the agent as tools.
// The servers listen on sandbox ports that Modal tunnels out, so the official
// MCP client connects to them from here.
import { createHash } from "node:crypto";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { Transport } from "@modelcontextprotocol/sdk/shared/transport.js";

import type { SandboxHandle } from "./runtime.js";
import type { SandboxToolSpec } from "./tools.js";

// A streamable-HTTP MCP server, by its URL inside the sandbox.
export interface McpServer {
  name: string;
  url: string;
}

export interface McpSession {
  tools: AgentTool<any>[];
  specs: SandboxToolSpec[];
  close(): Promise<void>;
}

const CONNECT_ATTEMPTS = 5;
const CONNECT_RETRY_DELAY_MS = 3_000;

/** The sandbox ports the servers listen on, for Modal to tunnel. */
export function mcpServerPorts(servers: readonly McpServer[]): number[] {
  return [...new Set(servers.map((server) => sandboxAddress(server).port))];
}

/**
 * Connects to every server through the sandbox's tunnels and lists their
 * tools. Connecting retries while the servers are still starting.
 */
export async function connectMcp(
  sandbox: SandboxHandle,
  servers: readonly McpServer[],
  retryDelayMs = CONNECT_RETRY_DELAY_MS,
): Promise<McpSession> {
  if (sandbox.tunnels === undefined) throw new Error("MCP servers need a sandbox with port tunnels");
  const tunnels = await sandbox.tunnels();
  const clients: Client[] = [];
  const close = async () => {
    await Promise.all(clients.map(async (client) => await client.close().catch(() => undefined)));
  };
  try {
    const perServer = await Promise.all(servers.map(async (server) => {
      const { port, path } = sandboxAddress(server);
      const tunnel = tunnels[port];
      if (tunnel === undefined) throw new Error(`Sandbox port ${port} of MCP server ${server.name} is not tunneled`);
      const client = await withRetries(async () => {
        const candidate = new Client({ name: "dari-training", version: "1" });
        // The SDK's own types disagree under exactOptionalPropertyTypes.
        await candidate.connect(new StreamableHTTPClientTransport(new URL(path, tunnel.url)) as Transport);
        return candidate;
      }, retryDelayMs);
      clients.push(client);
      const { tools } = await client.listTools();
      return tools.map((tool) => ({ server, client, tool }));
    }));
    const tools = perServer.flat().map(({ server, client, tool }) => ({
      name: mcpToolName(server.name, tool.name),
      label: tool.name,
      description: `[${server.name}] ${tool.description ?? tool.name}`,
      parameters: tool.inputSchema,
      execute: async (_toolCallId: string, params: Record<string, unknown> | undefined) => {
        const result = await client.callTool({ name: tool.name, arguments: params ?? {} });
        const content = Array.isArray(result.content) ? result.content as Array<Record<string, unknown>> : [];
        const text = content
          .map((item) => item["type"] === "text" && typeof item["text"] === "string" ? item["text"] : JSON.stringify(item))
          .join("\n");
        if (result.isError === true) throw new Error(text || `${tool.name} failed`);
        return { content: [{ type: "text", text }], details: undefined };
      },
    }));
    return {
      tools: tools as unknown as AgentTool<any>[],
      specs: tools.map((tool) => ({ name: tool.name, description: tool.description, parametersSchema: tool.parameters })),
      close,
    };
  } catch (error) {
    await close();
    throw error;
  }
}

function sandboxAddress(server: McpServer): { port: number; path: string } {
  const url = new URL(server.url);
  if (url.port === "") throw new Error(`MCP server ${server.name} url needs an explicit port: ${server.url}`);
  return { port: Number(url.port), path: `${url.pathname}${url.search}` };
}

async function withRetries<T>(operation: () => Promise<T>, delayMs: number): Promise<T> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await operation();
    } catch (error) {
      if (attempt >= CONNECT_ATTEMPTS) throw error;
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }
}

// Provider tool names allow [a-zA-Z0-9_-] and at most 64 characters; a longer
// name keeps a hash of the whole so truncation cannot collide.
function mcpToolName(server: string, tool: string): string {
  const name = `${server}__${tool}`.replace(/[^a-zA-Z0-9_-]/g, "_");
  if (name.length <= 64) return name;
  return `${name.slice(0, 55)}_${createHash("sha256").update(name).digest("hex").slice(0, 8)}`;
}
