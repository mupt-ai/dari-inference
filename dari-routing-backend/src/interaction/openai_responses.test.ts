import { expect, test } from "bun:test";

import { interactionToChatCompletions } from "./chat_completions";
import { requiredCapabilitiesFor } from "./capabilities";
import { openAIResponsesToInteraction } from "./openai_responses";
import { encodeProviderContinuationState } from "./provider_continuation_state";

test("Responses ingress preserves ordered reasoning, message, function, custom, and result items", () => {
  const continuation = {
    kind: "openai_reasoning" as const,
    source: { provider: "openai", api: "openai-responses", model: "gpt-5.5" },
    encryptedContent: "opaque-input",
  };
  const request = openAIResponsesToInteraction({
    model: "dari/routing",
    instructions: "Work carefully.",
    input: [
      {
        type: "reasoning",
        id: "rs_1",
        summary: [{ type: "summary_text", text: "Checked the plan." }],
        content: [{ type: "reasoning_text", text: "Readable reasoning." }],
        encrypted_content: encodeProviderContinuationState(continuation),
      },
      {
        type: "message",
        id: "msg_1",
        role: "assistant",
        phase: "commentary",
        content: [{ type: "output_text", text: "I will inspect the files." }],
      },
      {
        type: "function_call",
        id: "fc_1",
        call_id: "call_1",
        namespace: "repo",
        name: "read_file",
        arguments: "{\"path\":\"src/a.ts\"}",
        status: "completed",
      },
      {
        type: "function_call_output",
        id: "out_1",
        call_id: "call_1",
        output: [
          { type: "input_text", text: "file contents" },
          { type: "input_image", image_url: "data:image/png;base64,aGVsbG8=", detail: "auto" },
        ],
      },
      {
        type: "custom_tool_call",
        id: "ct_1",
        call_id: "call_2",
        name: "apply_patch",
        input: "*** Begin Patch",
      },
      {
        type: "custom_tool_call_output",
        id: "cto_1",
        call_id: "call_2",
        name: "apply_patch",
        output: "Done!",
      },
    ],
    tools: [
      {
        type: "namespace",
        name: "repo",
        tools: [
          {
            type: "function",
            name: "read_file",
            description: "Read a file.",
            parameters: { type: "object" },
            strict: true,
          },
        ],
      },
      {
        type: "custom",
        name: "apply_patch",
        description: "Apply a patch.",
        format: { type: "grammar", syntax: "lark", definition: "start: /.+/" },
      },
    ],
    tool_choice: { type: "function", namespace: "repo", name: "read_file" },
    parallel_tool_calls: true,
    reasoning: { effort: "high" },
    text: { format: { type: "json_schema", name: "result", schema: { type: "object" }, strict: true } },
    prompt_cache_key: "thread-1",
    stream: true,
    client_metadata: { originator: "codex_cli_rs" },
  });

  expect(request.items.map((item) => item.type)).toEqual([
    "reasoning",
    "message",
    "tool_call",
    "tool_result",
    "tool_call",
    "tool_result",
  ]);
  expect(request.items[0]).toEqual({
    type: "reasoning",
    id: "rs_1",
    summary: ["Checked the plan."],
    content: ["Readable reasoning."],
    continuation,
  });
  expect(request.items[1]).toMatchObject({
    type: "message",
    content: [{ type: "text", text: "I will inspect the files." }],
    contentShape: "parts",
  });
  expect(request.items[2]).toEqual({
    type: "tool_call",
    id: "fc_1",
    callId: "call_1",
    kind: "function",
    namespace: "repo",
    name: "read_file",
    input: "{\"path\":\"src/a.ts\"}",
    status: "completed",
  });
  expect(request.items[4]).toMatchObject({ id: "ct_1", callId: "call_2", kind: "custom", name: "apply_patch" });
  expect(request.tools).toHaveLength(2);
  expect(request.tools[0]).toMatchObject({ kind: "function", namespace: "repo", name: "read_file", strict: true });
  expect(request.tools[1]).toMatchObject({ kind: "custom", name: "apply_patch", format: { type: "grammar" } });
  expect(request.toolChoice).toEqual({ kind: "function", namespace: "repo", name: "read_file" });
  expect(request.reasoning).toEqual({ effort: "high" });
  expect(request.responseFormat).toEqual({ type: "json_schema", name: "result", schema: { type: "object" }, strict: true });
  expect(requiredCapabilitiesFor(request)).toEqual([
    "image_input",
    "structured_output",
  ]);
  expect(request.promptCacheKey).toBe("thread-1");
  expect(request.parallelToolCalls).toBe(true);
  expect(request.metadata).toEqual({ client_metadata: { originator: "codex_cli_rs" } });
  expect(request.routing).toBeUndefined();

  const providerBridge = interactionToChatCompletions(request);
  expect(providerBridge.routing).toBeUndefined();
  expect(providerBridge.messages?.[0]).toEqual({ role: "system", content: "Work carefully." });
  expect(providerBridge.messages?.[1]).toEqual({ role: "assistant", content: "Checked the plan.\nReadable reasoning." });
  expect(providerBridge.messages?.[2]).toMatchObject({
    role: "assistant",
    tool_calls: [{ id: "call_1", function: { name: "repo__read_file", arguments: "{\"path\":\"src/a.ts\"}" } }],
  });
});

test("Responses ingress maps the OpenAI none reasoning effort to Dari off", () => {
  const request = openAIResponsesToInteraction({
    model: "dari/routing",
    input: "answer directly",
    reasoning: { effort: "none" },
  });

  expect(request.reasoning).toEqual({ effort: "off" });
});

test("Responses ingress rejects Dari's internal off spelling on the OpenAI wire", () => {
  expect(() => openAIResponsesToInteraction({
    model: "dari/routing",
    input: "answer directly",
    reasoning: { effort: "off" },
  })).toThrow("reasoning.effort is not supported");
});

test("Responses ingress rejects unsupported models at the protocol boundary", () => {
  expect(() => openAIResponsesToInteraction({ model: "gpt-5.5", input: "hello" })).toThrow(
    "Only model 'dari/routing' is supported."
  );
});

test("Responses ingress rejects service tiers instead of silently ignoring them", () => {
  expect(() => openAIResponsesToInteraction({
    model: "dari/routing",
    input: "hello",
    service_tier: "priority",
  })).toThrow("service_tier is not supported by this router endpoint");
});

test("Responses ingress treats a null service tier as absent", () => {
  const request = openAIResponsesToInteraction({
    model: "dari/routing",
    input: "hello",
    service_tier: null,
  });

  expect(request.metadata).toBeUndefined();
});

test("Responses ingress rejects unsupported hosted tool declarations", () => {
  for (const type of [
    "web_search",
    "web_search_preview",
    "file_search",
    "code_interpreter",
    "computer_use",
    "image_generation",
    "mcp",
    "mcp_call",
  ]) {
    expect(() => openAIResponsesToInteraction({
      model: "dari/routing",
      input: "use the hosted tool",
      tools: [{ type }],
    })).toThrow(`Tool type '${type}' is not supported by this router MVP.`);
  }
});

test("Responses ingress rejects remote images before provider routing", () => {
  expect(() =>
    openAIResponsesToInteraction({
      model: "dari/routing",
      input: [
        {
          type: "message",
          role: "user",
          content: [{ type: "input_image", image_url: "https://example.com/image.png" }],
        },
      ],
    })
  ).toThrow("must be a base64 image data URL");

  expect(() =>
    openAIResponsesToInteraction({
      model: "dari/routing",
      input: [{
        type: "message",
        role: "user",
        content: [{ type: "input_image", image_url: "data:image/png;base64,aGVsbG8=", detail: "high" }],
      }],
    })
  ).toThrow("detail must be omitted or 'auto'");
});

test("Responses ingress rejects incomplete JSON schema formats", () => {
  expect(() => openAIResponsesToInteraction({
    model: "dari/routing",
    input: "hello",
    text: { format: { type: "json_schema", schema: { type: "object" } } },
  })).toThrow("text.format.name must be a non-empty string");
  expect(() => openAIResponsesToInteraction({
    model: "dari/routing",
    input: "hello",
    text: { format: { type: "json_schema", name: "result" } },
  })).toThrow("text.format.schema must be a JSON schema object");
});

test("Responses ingress rejects unadvertised reasoning summary and verbosity controls", () => {
  expect(() => openAIResponsesToInteraction({
    model: "dari/routing",
    input: "hello",
    reasoning: { summary: "auto" },
  })).toThrow("reasoning.summary is not supported by this router MVP");
  expect(() => openAIResponsesToInteraction({
    model: "dari/routing",
    input: "hello",
    text: { verbosity: "low" },
  })).toThrow("text.verbosity is not supported by this router MVP");
});

test("Responses ingress rejects malformed function arguments", () => {
  for (const argumentsValue of ["not json", "[]"]) {
    expect(() => openAIResponsesToInteraction({
      model: "dari/routing",
      input: [{
        type: "function_call",
        call_id: "call_1",
        name: "read_file",
        arguments: argumentsValue,
      }],
    })).toThrow("input.function_call.arguments must contain a JSON object");
  }
});

test.each(["agent_message", "local_shell_call", "tool_search_call", "compaction", "context_compaction"])(
  "Responses ingress rejects unsupported %s items explicitly",
  (type) => {
    expect(() => openAIResponsesToInteraction({ model: "dari/routing", input: [{ type }] })).toThrow(
      `Responses input item type '${type}' is not supported`
    );
  }
);

test("Responses ingress rejects unknown content parts instead of dropping them", () => {
  expect(() =>
    openAIResponsesToInteraction({
      model: "dari/routing",
      input: [{ type: "message", role: "user", content: [{ type: "input_file", file_id: "file_1" }] }],
    })
  ).toThrow("Responses content part type 'input_file' is not supported");
});

test("Responses ingress omits unknown raw reasoning state without inventing provenance", () => {
  const request = openAIResponsesToInteraction({
    model: "dari/routing",
    input: [{ type: "reasoning", summary: [], encrypted_content: "provider-native-ciphertext" }],
  });

  expect(request.items).toEqual([{ type: "reasoning", summary: [], content: [] }]);
});

test("Responses ingress rejects tool names made ambiguous by namespace encoding", () => {
  expect(() =>
    openAIResponsesToInteraction({
      model: "dari/routing",
      input: "hello",
      tools: [
        {
          type: "namespace",
          name: "repo",
          tools: [{ type: "function", name: "read", parameters: { type: "object" } }],
        },
        { type: "function", name: "repo__read", parameters: { type: "object" } },
      ],
    })
  ).toThrow("repo__read' is ambiguous");
});
