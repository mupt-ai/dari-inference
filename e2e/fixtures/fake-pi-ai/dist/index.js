const ZERO_COST = {
  input: 0,
  output: 0,
  cacheRead: 0,
  cacheWrite: 0,
  total: 0
};

const ZERO_USAGE = {
  input: 0,
  output: 0,
  cacheRead: 0,
  cacheWrite: 0,
  totalTokens: 0,
  cost: ZERO_COST
};

export function getModel(provider, id) {
  return {
    id,
    name: id,
    provider,
    api: provider === "anthropic" ? "anthropic-messages" : "openai-chat",
    baseUrl: `https://e2e.invalid/${provider}`,
    input: ["text", "image"],
    contextWindow: 128000,
    maxTokens: 16384,
    cost: ZERO_COST
  };
}

export async function complete(model, context, options = {}) {
  const messages = Array.isArray(context?.messages) ? context.messages : [];
  const lastUserIndex = findLastUserIndex(messages);
  const lastUserText = collectUserTextAt(messages, lastUserIndex).toLowerCase();
  const toolResultText = collectLatestToolResultAfter(messages, lastUserIndex);

  if (lastUserText.includes("force provider failure")) {
    throw new Error("E2E_PROVIDER_FAILURE");
  }

  if (toolResultText !== "") {
    return assistantText(
      model,
      options,
      `E2E_TOOL_RESULT ${toolResultText} provider=${model.provider} model=${model.id} apiKey=${options.apiKey ?? ""}`
    );
  }

  if (lastUserText.includes("runtime env")) {
    return assistantToolCall("bash", "e2e_runtime_env", {
      command:
        "printf 'INTERNAL_API_TOKEN=%s\\nLLM_OVERRIDE_PRESENT=%s\\n' \"${INTERNAL_API_TOKEN:-missing}\" \"${_DARI_SESSION_LLM_API_KEY:+present}\"",
      timeout: 10
    });
  }

  if (lastUserText.includes("read uploaded file")) {
    return assistantToolCall("bash", "e2e_read_upload", {
      command: "set -eu; find .dari/uploads -maxdepth 4 -type f -print -exec cat {} \\;",
      timeout: 10
    });
  }

  if (lastUserText.includes("write workspace archive file")) {
    return assistantToolCall("write", "e2e_write_workspace", {
      path: "reports/e2e-workspace.txt",
      content: "workspace archive e2e content\n"
    });
  }

  if (lastUserText.includes("call sandbox echo custom tool")) {
    return assistantToolCall("sandbox_echo", "sandbox_echo_call", {
      text: "sandbox-echo-e2e"
    });
  }

  if (lastUserText.includes("check extension tool guard")) {
    return assistantToolCall("bash", "tool_guard_probe", {
      command: "printf E2E_EXTENSION_BLOCK_ME",
      timeout: 10
    });
  }

  if (lastUserText.includes("call external webhook")) {
    return assistantToolCall("external_lookup", "webhook_lookup_call", {
      query: "webhook-e2e"
    });
  }

  if (lastUserText.includes("call external manual")) {
    return assistantToolCall("external_lookup", "manual_lookup_call", {
      query: "manual-e2e"
    });
  }

  return assistantText(
    model,
    options,
    `E2E_REPLY provider=${model.provider} model=${model.id} apiKey=${options.apiKey ?? ""} user=${collectLastUserText(messages)}`
  );
}

function assistantText(model, options, text) {
  return {
    role: "assistant",
    api: model.api,
    provider: model.provider,
    model: model.id,
    content: [{ type: "text", text }],
    stopReason: "stop",
    usage: ZERO_USAGE,
    timestamp: 0,
    raw: { provider: "e2e-fake-pi-ai", apiKey: options.apiKey ?? "" }
  };
}

function assistantToolCall(name, id, args) {
  return {
    role: "assistant",
    content: [{ type: "toolCall", id, name, arguments: args }],
    stopReason: "toolUse",
    usage: ZERO_USAGE,
    timestamp: 0,
    raw: { provider: "e2e-fake-pi-ai" }
  };
}

function collectLastUserText(messages) {
  return collectUserTextAt(messages, findLastUserIndex(messages));
}

function findLastUserIndex(messages) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role === "user") {
      return index;
    }
  }
  return -1;
}

function collectUserTextAt(messages, index) {
  if (index >= 0) {
    return flattenContent(messages[index]?.content);
  }
  return "";
}

function collectLatestToolResultAfter(messages, userIndex) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (index <= userIndex) {
      return "";
    }
    const message = messages[index];
    if (message?.role === "toolResult") {
      return flattenContent(message.content ?? message.result ?? message);
    }
  }
  return "";
}

function flattenContent(value) {
  if (value == null) {
    return "";
  }
  if (typeof value === "string") {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map(flattenContent).join(" ");
  }
  if (typeof value === "object") {
    if (typeof value.text === "string") {
      return value.text;
    }
    if (typeof value.output === "string") {
      return value.output;
    }
    if (typeof value.result === "string") {
      return value.result;
    }
    return JSON.stringify(value);
  }
  return String(value);
}
