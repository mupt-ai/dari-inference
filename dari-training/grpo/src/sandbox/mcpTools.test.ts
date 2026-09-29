import { randomUUID } from "node:crypto";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { McpServer as SdkServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import type { Transport } from "@modelcontextprotocol/sdk/shared/transport.js";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { z } from "zod";

import { connectMcp, mcpServerPorts } from "./mcpTools.js";

// A real streamable-HTTP MCP server, standing in for the sandbox's tunnel.
let server: Server;
let tunnelUrl: string;

beforeAll(async () => {
  const transports = new Map<string, StreamableHTTPServerTransport>();
  server = createServer(async (request, response) => {
    const session = request.headers["mcp-session-id"] as string | undefined;
    let transport = session === undefined ? undefined : transports.get(session);
    if (transport === undefined) {
      transport = new StreamableHTTPServerTransport({
        sessionIdGenerator: randomUUID,
        onsessioninitialized: (id) => { transports.set(id, transport!); },
      });
      const mcp = new SdkServer({ name: "deals", version: "1" });
      mcp.registerTool("get.deal", { description: "Look up a deal.", inputSchema: { id: z.string() } }, async ({ id }) =>
        id === "missing"
          ? { content: [{ type: "text", text: "no such deal" }], isError: true }
          : { content: [{ type: "text", text: `deal ${id}` }] });
      await mcp.connect(transport as Transport);
    }
    await transport.handleRequest(request, response);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  tunnelUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
});

const servers = [{ name: "deal cloud", url: "http://127.0.0.1:39101/mcp" }];
const tunneled = { tunnels: async () => ({ 39101: { url: tunnelUrl } }) } as any;

describe("MCP tools", () => {
  it("tunnels the servers' ports", () => {
    expect(mcpServerPorts([...servers, { name: "again", url: "http://127.0.0.1:39101/other" }])).toEqual([39101]);
    expect(() => mcpServerPorts([{ name: "x", url: "http://localhost/mcp" }])).toThrow("explicit port");
  });

  it("lists a server's tools and calls them through the tunnel", async () => {
    const session = await connectMcp(tunneled, servers);
    try {
      expect(session.specs).toMatchObject([{ name: "deal_cloud__get_deal", description: "[deal cloud] Look up a deal." }]);
      const [tool] = session.tools;
      await expect(tool!.execute("call", { id: "d-7" })).resolves.toMatchObject({
        content: [{ type: "text", text: "deal d-7" }],
      });
      await expect(tool!.execute("call", { id: "missing" })).rejects.toThrow("no such deal");
    } finally {
      await session.close();
    }
  });

  it("fails when a server's port has no tunnel", async () => {
    await expect(connectMcp({ tunnels: async () => ({}) } as any, servers, 1)).rejects.toThrow("not tunneled");
  });
});
