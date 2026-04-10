/**
 * Agent loop that works with AgentMessage throughout.
 * Transforms to Message[] only at the LLM call boundary.
 */
import { EventStream, streamSimple, validateToolArguments, } from "@mariozechner/pi-ai";
/**
 * Start an agent loop with a new prompt message.
 * The prompt is added to the context and events are emitted for it.
 */
export function agentLoop(prompts, context, config, signal, streamFn) {
    const stream = createAgentStream();
    void runAgentLoop(prompts, context, config, async (event) => {
        stream.push(event);
    }, signal, streamFn).then((messages) => {
        stream.end(messages);
    });
    return stream;
}
/**
 * Continue an agent loop from the current context without adding a new message.
 * Used for retries - context already has user message or tool results.
 *
 * **Important:** The last message in context must convert to a `user` or `toolResult` message
 * via `convertToLlm`. If it doesn't, the LLM provider will reject the request.
 * This cannot be validated here since `convertToLlm` is only called once per turn.
 */
export function agentLoopContinue(context, config, signal, streamFn) {
    if (context.messages.length === 0) {
        throw new Error("Cannot continue: no messages in context");
    }
    if (context.messages[context.messages.length - 1].role === "assistant") {
        throw new Error("Cannot continue from message role: assistant");
    }
    const stream = createAgentStream();
    void runAgentLoopContinue(context, config, async (event) => {
        stream.push(event);
    }, signal, streamFn).then((messages) => {
        stream.end(messages);
    });
    return stream;
}
export async function runAgentLoop(prompts, context, config, emit, signal, streamFn) {
    const newMessages = [...prompts];
    const currentContext = {
        ...context,
        messages: [...context.messages, ...prompts],
    };
    await emit({ type: "agent_start" });
    await emit({ type: "turn_start" });
    for (const prompt of prompts) {
        await emit({ type: "message_start", message: prompt });
        await emit({ type: "message_end", message: prompt });
    }
    await runLoop(currentContext, newMessages, config, signal, emit, streamFn);
    return newMessages;
}
export async function runAgentLoopContinue(context, config, emit, signal, streamFn) {
    if (context.messages.length === 0) {
        throw new Error("Cannot continue: no messages in context");
    }
    if (context.messages[context.messages.length - 1].role === "assistant") {
        throw new Error("Cannot continue from message role: assistant");
    }
    const newMessages = [];
    const currentContext = { ...context };
    await emit({ type: "agent_start" });
    await emit({ type: "turn_start" });
    await runLoop(currentContext, newMessages, config, signal, emit, streamFn);
    return newMessages;
}
export function initializeLoopState(prompts, context, config) {
    return {
        systemPrompt: context.systemPrompt,
        messages: [...context.messages, ...prompts],
        newMessages: [...prompts],
        phase: "awaiting_assistant",
        toolExecution: config?.toolExecution ?? "parallel",
        pendingPromptMessages: [...prompts],
        pendingSteeringMessages: [],
        pendingFollowUpMessages: [],
        pendingToolCalls: [],
        preparedToolCalls: [],
        executedToolCalls: [],
        completedToolResults: [],
        currentAssistantMessage: undefined,
        firstTurn: true,
        initialSteeringChecked: false,
        terminalStatus: "running",
    };
}
export async function stepLoop(state, command, runtime, signal) {
    const nextState = cloneLoopState(state);
    const events = [];
    const emit = (event) => {
        events.push(event);
    };
    switch (command.type) {
        case "run_assistant_turn":
            return runAssistantTurnStep(nextState, runtime, signal, emit, events);
        case "prepare_tool_calls":
            return prepareToolCallsStep(nextState, runtime, signal, emit, events);
        case "complete_tool_call":
            return completeToolCallStep(nextState, command, runtime, signal, emit, events);
        case "finalize_turn":
            return finalizeTurnStep(nextState, runtime, emit, events);
        case "check_follow_up":
            return checkFollowUpStep(nextState, runtime, emit, events);
    }
}
function createAgentStream() {
    return new EventStream((event) => event.type === "agent_end", (event) => (event.type === "agent_end" ? event.messages : []));
}
async function runAssistantTurnStep(state, runtime, signal, emit, events) {
    assertPhase(state, "awaiting_assistant", "run_assistant_turn");
    if (state.firstTurn) {
        await emit({ type: "agent_start" });
    }
    await emit({ type: "turn_start" });
    await emitPendingPromptMessages(state, emit);
    if (!state.initialSteeringChecked) {
        state.pendingSteeringMessages = (await runtime.config.getSteeringMessages?.()) || [];
        state.initialSteeringChecked = true;
    }
    await injectPendingMessages(state, state.pendingSteeringMessages, emit);
    state.pendingSteeringMessages = [];
    await injectPendingMessages(state, state.pendingFollowUpMessages, emit);
    state.pendingFollowUpMessages = [];
    let providerRequestPayload;
    const config = wrapConfigWithPayloadCapture(runtime.config, (payload) => {
        providerRequestPayload = payload;
    });
    state.phase = "assistant_streaming";
    const context = createLoopContext(state, runtime.tools);
    const message = await streamAssistantResponse(context, config, signal, emit, runtime.streamFn);
    state.currentAssistantMessage = message;
    state.newMessages.push(message);
    state.pendingToolCalls = message.content.filter((content) => content.type === "toolCall");
    state.preparedToolCalls = [];
    state.executedToolCalls = [];
    state.completedToolResults = [];
    state.firstTurn = false;
    if (message.stopReason === "error" || message.stopReason === "aborted") {
        state.phase = "failed";
        state.terminalStatus = "failed";
        await emit({ type: "turn_end", message, toolResults: [] });
        await emit({ type: "agent_end", messages: state.newMessages });
        return createStepResult(state, events, "failed", {
            providerRequestPayload,
            terminalMessages: state.newMessages,
        });
    }
    if (state.pendingToolCalls.length > 0) {
        state.phase = "awaiting_tool_preflight";
        return createStepResult(state, events, "prepare_tool_calls", { providerRequestPayload });
    }
    state.phase = "awaiting_turn_close";
    return createStepResult(state, events, "finalize_turn", { providerRequestPayload });
}
async function prepareToolCallsStep(state, runtime, signal, emit, events) {
    assertPhase(state, "awaiting_tool_preflight", "prepare_tool_calls");
    const assistantMessage = state.currentAssistantMessage;
    if (!assistantMessage) {
        throw new Error("Cannot prepare tool calls without an assistant message");
    }
    if (state.pendingToolCalls.length === 0) {
        state.phase = "awaiting_turn_close";
        return createStepResult(state, events, "finalize_turn");
    }
    if (state.toolExecution === "parallel") {
        const toolExecutionRequests = [];
        while (state.pendingToolCalls.length > 0) {
            const toolCall = state.pendingToolCalls.shift();
            if (!toolCall) {
                break;
            }
            await emit({
                type: "tool_execution_start",
                toolCallId: toolCall.id,
                toolName: toolCall.name,
                args: toolCall.arguments,
            });
            const preparation = await prepareToolCall(createLoopContext(state, runtime.tools), assistantMessage, toolCall, runtime.config, signal);
            if (preparation.kind === "immediate") {
                const message = await emitToolCallOutcome(toolCall, preparation.result, preparation.isError, emit);
                state.completedToolResults.push(createCompletedToolCallSnapshot(toolCall, undefined, preparation.result, preparation.isError, message));
                continue;
            }
            const prepared = createPreparedToolCallSnapshot(preparation);
            state.preparedToolCalls.push(prepared);
            toolExecutionRequests.push(createToolExecutionRequest(prepared));
        }
        if (toolExecutionRequests.length > 0) {
            state.phase = "awaiting_tool_execution";
            return createStepResult(state, events, "complete_tool_call", { toolExecutionRequests });
        }
        state.phase = "awaiting_turn_close";
        return createStepResult(state, events, "finalize_turn");
    }
    const toolCall = state.pendingToolCalls.shift();
    if (!toolCall) {
        state.phase = "awaiting_turn_close";
        return createStepResult(state, events, "finalize_turn");
    }
    await emit({
        type: "tool_execution_start",
        toolCallId: toolCall.id,
        toolName: toolCall.name,
        args: toolCall.arguments,
    });
    const preparation = await prepareToolCall(createLoopContext(state, runtime.tools), assistantMessage, toolCall, runtime.config, signal);
    if (preparation.kind === "immediate") {
        const message = await emitToolCallOutcome(toolCall, preparation.result, preparation.isError, emit);
        state.completedToolResults.push(createCompletedToolCallSnapshot(toolCall, undefined, preparation.result, preparation.isError, message));
        if (state.pendingToolCalls.length > 0) {
            return createStepResult(state, events, "prepare_tool_calls");
        }
        state.phase = "awaiting_turn_close";
        return createStepResult(state, events, "finalize_turn");
    }
    const prepared = createPreparedToolCallSnapshot(preparation);
    state.preparedToolCalls = [prepared];
    state.phase = "awaiting_tool_execution";
    return createStepResult(state, events, "complete_tool_call", {
        toolExecutionRequests: [createToolExecutionRequest(prepared)],
    });
}
async function completeToolCallStep(state, command, runtime, signal, emit, events) {
    assertPhase(state, "awaiting_tool_execution", "complete_tool_call");
    const assistantMessage = state.currentAssistantMessage;
    if (!assistantMessage) {
        throw new Error("Cannot complete a tool call without an assistant message");
    }
    if (!state.preparedToolCalls.some((prepared) => prepared.toolCallId === command.toolCallId)) {
        throw new Error(`Unknown prepared tool call: ${command.toolCallId}`);
    }
    if (state.executedToolCalls.some((executed) => executed.toolCallId === command.toolCallId)) {
        throw new Error(`Tool call already completed: ${command.toolCallId}`);
    }
    state.executedToolCalls.push({
        toolCallId: command.toolCallId,
        result: command.result,
        isError: command.isError,
    });
    while (state.preparedToolCalls.length > 0) {
        const nextPrepared = state.preparedToolCalls[0];
        const executedIndex = state.executedToolCalls.findIndex((executed) => executed.toolCallId === nextPrepared.toolCallId);
        if (executedIndex === -1) {
            break;
        }
        const [prepared] = state.preparedToolCalls.splice(0, 1);
        const [executed] = state.executedToolCalls.splice(executedIndex, 1);
        const message = await finalizeExecutedToolCall(createLoopContext(state, runtime.tools), assistantMessage, createFinalizablePreparedToolCall(prepared), executed, runtime.config, signal, emit);
        state.completedToolResults.push(createCompletedToolCallSnapshot({
            type: "toolCall",
            id: prepared.toolCallId,
            name: prepared.toolName,
            arguments: prepared.rawArguments,
        }, prepared.args, executed.result, executed.isError, message));
    }
    if (state.preparedToolCalls.length > 0) {
        return createStepResult(state, events, "complete_tool_call");
    }
    if (state.pendingToolCalls.length > 0) {
        state.phase = "awaiting_tool_preflight";
        return createStepResult(state, events, "prepare_tool_calls");
    }
    state.phase = "awaiting_turn_close";
    return createStepResult(state, events, "finalize_turn");
}
async function finalizeTurnStep(state, runtime, emit, events) {
    assertPhase(state, "awaiting_turn_close", "finalize_turn");
    const assistantMessage = state.currentAssistantMessage;
    if (!assistantMessage) {
        throw new Error("Cannot finalize a turn without an assistant message");
    }
    const hasToolCalls = assistantMessage.content.some((content) => content.type === "toolCall");
    const toolResultMessages = state.completedToolResults.map((result) => result.message);
    for (const result of toolResultMessages) {
        state.messages.push(result);
        state.newMessages.push(result);
    }
    await emit({
        type: "turn_end",
        message: assistantMessage,
        toolResults: toolResultMessages,
    });
    state.pendingSteeringMessages = (await runtime.config.getSteeringMessages?.()) || [];
    clearTurnState(state);
    if (hasToolCalls || state.pendingSteeringMessages.length > 0) {
        state.phase = "awaiting_assistant";
        return createStepResult(state, events, "run_assistant_turn");
    }
    state.phase = "awaiting_follow_up";
    return createStepResult(state, events, "check_follow_up");
}
async function checkFollowUpStep(state, runtime, emit, events) {
    assertPhase(state, "awaiting_follow_up", "check_follow_up");
    state.pendingFollowUpMessages = (await runtime.config.getFollowUpMessages?.()) || [];
    if (state.pendingFollowUpMessages.length > 0) {
        state.phase = "awaiting_assistant";
        return createStepResult(state, events, "run_assistant_turn");
    }
    state.phase = "completed";
    state.terminalStatus = "completed";
    await emit({ type: "agent_end", messages: state.newMessages });
    return createStepResult(state, events, "completed", { terminalMessages: state.newMessages });
}
function cloneLoopState(state) {
    return {
        ...state,
        messages: state.messages.slice(),
        newMessages: state.newMessages.slice(),
        pendingPromptMessages: state.pendingPromptMessages.slice(),
        pendingSteeringMessages: state.pendingSteeringMessages.slice(),
        pendingFollowUpMessages: state.pendingFollowUpMessages.slice(),
        pendingToolCalls: state.pendingToolCalls.slice(),
        preparedToolCalls: state.preparedToolCalls.map((prepared) => ({ ...prepared })),
        executedToolCalls: state.executedToolCalls.map((executed) => ({ ...executed })),
        completedToolResults: state.completedToolResults.map((completed) => ({ ...completed })),
    };
}
function createLoopContext(state, tools) {
    return {
        systemPrompt: state.systemPrompt,
        messages: state.messages,
        tools,
    };
}
async function emitPendingPromptMessages(state, emit) {
    for (const message of state.pendingPromptMessages) {
        await emit({ type: "message_start", message });
        await emit({ type: "message_end", message });
    }
    state.pendingPromptMessages = [];
}
async function injectPendingMessages(state, messages, emit) {
    for (const message of messages) {
        await emit({ type: "message_start", message });
        await emit({ type: "message_end", message });
        state.messages.push(message);
        state.newMessages.push(message);
    }
}
function wrapConfigWithPayloadCapture(config, onPayload) {
    return {
        ...config,
        onPayload: async (payload, model) => {
            onPayload(payload);
            return config.onPayload?.(payload, model);
        },
    };
}
function createPreparedToolCallSnapshot(prepared) {
    return {
        toolCallId: prepared.toolCall.id,
        toolName: prepared.toolCall.name,
        rawArguments: prepared.toolCall.arguments,
        args: prepared.args,
    };
}
function createToolExecutionRequest(prepared) {
    return {
        toolCallId: prepared.toolCallId,
        toolName: prepared.toolName,
        rawArguments: prepared.rawArguments,
        args: prepared.args,
    };
}
function createCompletedToolCallSnapshot(toolCall, args, result, isError, message) {
    return {
        toolCallId: toolCall.id,
        toolName: toolCall.name,
        rawArguments: toolCall.arguments,
        args,
        result,
        isError,
        message,
    };
}
function createFinalizablePreparedToolCall(prepared) {
    return {
        toolCall: {
            type: "toolCall",
            id: prepared.toolCallId,
            name: prepared.toolName,
            arguments: prepared.rawArguments,
        },
        args: prepared.args,
    };
}
function clearTurnState(state) {
    state.pendingToolCalls = [];
    state.preparedToolCalls = [];
    state.executedToolCalls = [];
    state.completedToolResults = [];
    state.currentAssistantMessage = undefined;
}
function createStepResult(state, events, nextAction, options = {}) {
    return {
        state,
        events,
        nextAction,
        providerRequestPayload: options.providerRequestPayload,
        toolExecutionRequests: options.toolExecutionRequests,
        terminalMessages: options.terminalMessages,
    };
}
function assertPhase(state, phase, command) {
    if (state.phase !== phase) {
        throw new Error(`Cannot ${command} while loop phase is ${state.phase}`);
    }
}
/**
 * Main loop logic shared by agentLoop and agentLoopContinue.
 */
async function runLoop(currentContext, newMessages, config, signal, emit, streamFn) {
    let firstTurn = true;
    // Check for steering messages at start (user may have typed while waiting)
    let pendingMessages = (await config.getSteeringMessages?.()) || [];
    // Outer loop: continues when queued follow-up messages arrive after agent would stop
    while (true) {
        let hasMoreToolCalls = true;
        // Inner loop: process tool calls and steering messages
        while (hasMoreToolCalls || pendingMessages.length > 0) {
            if (!firstTurn) {
                await emit({ type: "turn_start" });
            }
            else {
                firstTurn = false;
            }
            // Process pending messages (inject before next assistant response)
            if (pendingMessages.length > 0) {
                for (const message of pendingMessages) {
                    await emit({ type: "message_start", message });
                    await emit({ type: "message_end", message });
                    currentContext.messages.push(message);
                    newMessages.push(message);
                }
                pendingMessages = [];
            }
            // Stream assistant response
            const message = await streamAssistantResponse(currentContext, config, signal, emit, streamFn);
            newMessages.push(message);
            if (message.stopReason === "error" || message.stopReason === "aborted") {
                await emit({ type: "turn_end", message, toolResults: [] });
                await emit({ type: "agent_end", messages: newMessages });
                return;
            }
            // Check for tool calls
            const toolCalls = message.content.filter((c) => c.type === "toolCall");
            hasMoreToolCalls = toolCalls.length > 0;
            const toolResults = [];
            if (hasMoreToolCalls) {
                toolResults.push(...(await executeToolCalls(currentContext, message, config, signal, emit)));
                for (const result of toolResults) {
                    currentContext.messages.push(result);
                    newMessages.push(result);
                }
            }
            await emit({ type: "turn_end", message, toolResults });
            pendingMessages = (await config.getSteeringMessages?.()) || [];
        }
        // Agent would stop here. Check for follow-up messages.
        const followUpMessages = (await config.getFollowUpMessages?.()) || [];
        if (followUpMessages.length > 0) {
            // Set as pending so inner loop processes them
            pendingMessages = followUpMessages;
            continue;
        }
        // No more messages, exit
        break;
    }
    await emit({ type: "agent_end", messages: newMessages });
}
/**
 * Stream an assistant response from the LLM.
 * This is where AgentMessage[] gets transformed to Message[] for the LLM.
 */
async function streamAssistantResponse(context, config, signal, emit, streamFn) {
    // Apply context transform if configured (AgentMessage[] → AgentMessage[])
    let messages = context.messages;
    if (config.transformContext) {
        messages = await config.transformContext(messages, signal);
    }
    // Convert to LLM-compatible messages (AgentMessage[] → Message[])
    const llmMessages = await config.convertToLlm(messages);
    // Build LLM context
    const llmContext = {
        systemPrompt: context.systemPrompt,
        messages: llmMessages,
        tools: context.tools,
    };
    const streamFunction = streamFn || streamSimple;
    // Resolve API key (important for expiring tokens)
    const resolvedApiKey = (config.getApiKey ? await config.getApiKey(config.model.provider) : undefined) || config.apiKey;
    const response = await streamFunction(config.model, llmContext, {
        ...config,
        apiKey: resolvedApiKey,
        signal,
    });
    let partialMessage = null;
    let addedPartial = false;
    for await (const event of response) {
        switch (event.type) {
            case "start":
                partialMessage = event.partial;
                context.messages.push(partialMessage);
                addedPartial = true;
                await emit({ type: "message_start", message: { ...partialMessage } });
                break;
            case "text_start":
            case "text_delta":
            case "text_end":
            case "thinking_start":
            case "thinking_delta":
            case "thinking_end":
            case "toolcall_start":
            case "toolcall_delta":
            case "toolcall_end":
                if (partialMessage) {
                    partialMessage = event.partial;
                    context.messages[context.messages.length - 1] = partialMessage;
                    await emit({
                        type: "message_update",
                        assistantMessageEvent: event,
                        message: { ...partialMessage },
                    });
                }
                break;
            case "done":
            case "error": {
                const finalMessage = await response.result();
                if (addedPartial) {
                    context.messages[context.messages.length - 1] = finalMessage;
                }
                else {
                    context.messages.push(finalMessage);
                }
                if (!addedPartial) {
                    await emit({ type: "message_start", message: { ...finalMessage } });
                }
                await emit({ type: "message_end", message: finalMessage });
                return finalMessage;
            }
        }
    }
    const finalMessage = await response.result();
    if (addedPartial) {
        context.messages[context.messages.length - 1] = finalMessage;
    }
    else {
        context.messages.push(finalMessage);
        await emit({ type: "message_start", message: { ...finalMessage } });
    }
    await emit({ type: "message_end", message: finalMessage });
    return finalMessage;
}
/**
 * Execute tool calls from an assistant message.
 */
async function executeToolCalls(currentContext, assistantMessage, config, signal, emit) {
    const toolCalls = assistantMessage.content.filter((c) => c.type === "toolCall");
    if (config.toolExecution === "sequential") {
        return executeToolCallsSequential(currentContext, assistantMessage, toolCalls, config, signal, emit);
    }
    return executeToolCallsParallel(currentContext, assistantMessage, toolCalls, config, signal, emit);
}
async function executeToolCallsSequential(currentContext, assistantMessage, toolCalls, config, signal, emit) {
    const results = [];
    for (const toolCall of toolCalls) {
        await emit({
            type: "tool_execution_start",
            toolCallId: toolCall.id,
            toolName: toolCall.name,
            args: toolCall.arguments,
        });
        const preparation = await prepareToolCall(currentContext, assistantMessage, toolCall, config, signal);
        if (preparation.kind === "immediate") {
            results.push(await emitToolCallOutcome(toolCall, preparation.result, preparation.isError, emit));
        }
        else {
            const executed = await executePreparedToolCall(preparation, signal, emit);
            results.push(await finalizeExecutedToolCall(currentContext, assistantMessage, preparation, executed, config, signal, emit));
        }
    }
    return results;
}
async function executeToolCallsParallel(currentContext, assistantMessage, toolCalls, config, signal, emit) {
    const results = [];
    const runnableCalls = [];
    for (const toolCall of toolCalls) {
        await emit({
            type: "tool_execution_start",
            toolCallId: toolCall.id,
            toolName: toolCall.name,
            args: toolCall.arguments,
        });
        const preparation = await prepareToolCall(currentContext, assistantMessage, toolCall, config, signal);
        if (preparation.kind === "immediate") {
            results.push(await emitToolCallOutcome(toolCall, preparation.result, preparation.isError, emit));
        }
        else {
            runnableCalls.push(preparation);
        }
    }
    const runningCalls = runnableCalls.map((prepared) => ({
        prepared,
        execution: executePreparedToolCall(prepared, signal, emit),
    }));
    for (const running of runningCalls) {
        const executed = await running.execution;
        results.push(await finalizeExecutedToolCall(currentContext, assistantMessage, running.prepared, executed, config, signal, emit));
    }
    return results;
}
function prepareToolCallArguments(tool, toolCall) {
    if (!tool.prepareArguments) {
        return toolCall;
    }
    const preparedArguments = tool.prepareArguments(toolCall.arguments);
    if (preparedArguments === toolCall.arguments) {
        return toolCall;
    }
    return {
        ...toolCall,
        arguments: preparedArguments,
    };
}
async function prepareToolCall(currentContext, assistantMessage, toolCall, config, signal) {
    const tool = currentContext.tools?.find((t) => t.name === toolCall.name);
    if (!tool) {
        return {
            kind: "immediate",
            result: createErrorToolResult(`Tool ${toolCall.name} not found`),
            isError: true,
        };
    }
    try {
        const preparedToolCall = prepareToolCallArguments(tool, toolCall);
        const validatedArgs = validateToolArguments(tool, preparedToolCall);
        if (config.beforeToolCall) {
            const beforeResult = await config.beforeToolCall({
                assistantMessage,
                toolCall,
                args: validatedArgs,
                context: currentContext,
            }, signal);
            if (beforeResult?.block) {
                return {
                    kind: "immediate",
                    result: createErrorToolResult(beforeResult.reason || "Tool execution was blocked"),
                    isError: true,
                };
            }
        }
        return {
            kind: "prepared",
            toolCall,
            tool,
            args: validatedArgs,
        };
    }
    catch (error) {
        return {
            kind: "immediate",
            result: createErrorToolResult(error instanceof Error ? error.message : String(error)),
            isError: true,
        };
    }
}
async function executePreparedToolCall(prepared, signal, emit) {
    const updateEvents = [];
    try {
        const result = await prepared.tool.execute(prepared.toolCall.id, prepared.args, signal, (partialResult) => {
            updateEvents.push(Promise.resolve(emit({
                type: "tool_execution_update",
                toolCallId: prepared.toolCall.id,
                toolName: prepared.toolCall.name,
                args: prepared.toolCall.arguments,
                partialResult,
            })));
        });
        await Promise.all(updateEvents);
        return { result, isError: false };
    }
    catch (error) {
        await Promise.all(updateEvents);
        return {
            result: createErrorToolResult(error instanceof Error ? error.message : String(error)),
            isError: true,
        };
    }
}
async function finalizeExecutedToolCall(currentContext, assistantMessage, prepared, executed, config, signal, emit) {
    let result = executed.result;
    let isError = executed.isError;
    if (config.afterToolCall) {
        const afterResult = await config.afterToolCall({
            assistantMessage,
            toolCall: prepared.toolCall,
            args: prepared.args,
            result,
            isError,
            context: currentContext,
        }, signal);
        if (afterResult) {
            result = {
                content: afterResult.content ?? result.content,
                details: afterResult.details ?? result.details,
            };
            isError = afterResult.isError ?? isError;
        }
    }
    return await emitToolCallOutcome(prepared.toolCall, result, isError, emit);
}
function createErrorToolResult(message) {
    return {
        content: [{ type: "text", text: message }],
        details: {},
    };
}
async function emitToolCallOutcome(toolCall, result, isError, emit) {
    await emit({
        type: "tool_execution_end",
        toolCallId: toolCall.id,
        toolName: toolCall.name,
        result,
        isError,
    });
    const toolResultMessage = {
        role: "toolResult",
        toolCallId: toolCall.id,
        toolName: toolCall.name,
        content: result.content,
        details: result.details,
        isError,
        timestamp: Date.now(),
    };
    await emit({ type: "message_start", message: toolResultMessage });
    await emit({ type: "message_end", message: toolResultMessage });
    return toolResultMessage;
}
//# sourceMappingURL=agent-loop.js.map
