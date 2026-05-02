import type { ToolDef } from "@mupt-ai/forge";

const stringProp = { type: "string" };

export const builtinToolSchemas: ToolDef[] = [
  { name: "read", description: "Read a UTF-8 text file from the sandbox.", parameters: { type: "object", properties: { path: stringProp }, required: ["path"] }, source: "builtin" },
  { name: "write", description: "Write content to a file in the sandbox.", parameters: { type: "object", properties: { path: stringProp, content: stringProp }, required: ["path", "content"] }, source: "builtin" },
  { name: "bash", description: "Run a shell command in the sandbox.", parameters: { type: "object", properties: { command: stringProp, timeoutMs: { type: "number" } }, required: ["command"] }, source: "builtin" },
  { name: "ls", description: "List directory entries.", parameters: { type: "object", properties: { path: stringProp } }, source: "builtin" },
  { name: "find", description: "Find files below a path.", parameters: { type: "object", properties: { path: stringProp, pattern: stringProp } }, source: "builtin" },
  { name: "grep", description: "Search files for text.", parameters: { type: "object", properties: { pattern: stringProp, path: stringProp }, required: ["pattern"] }, source: "builtin" },
  { name: "edit", description: "Replace exact text in a file.", parameters: { type: "object", properties: { path: stringProp, oldText: stringProp, newText: stringProp }, required: ["path", "oldText", "newText"] }, source: "builtin" },
];
