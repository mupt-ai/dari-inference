function cloneJson<T>(value: T): T {
	return value == null ? value : JSON.parse(JSON.stringify(value));
}

function normalizeUsage(usage: Record<string, any> | undefined) {
	return {
		inputTokens: usage?.inputTokens ?? usage?.input_tokens ?? 0,
		outputTokens: usage?.outputTokens ?? usage?.output_tokens ?? 0,
		totalTokens: usage?.totalTokens ?? usage?.total_tokens ?? 0,
	};
}

function normalizeAssistantEvent(event: Record<string, any>, message: Record<string, any>) {
	if (event.type === "start") {
		return { type: "start", partial: cloneJson(message) };
	}
	if (event.type === "text_start") {
		message.content[event.contentIndex] = { type: "text", text: "" };
		return { type: "text_start", contentIndex: event.contentIndex, partial: cloneJson(message) };
	}
	if (event.type === "text_delta") {
		const block = message.content[event.contentIndex] ?? { type: "text", text: "" };
		block.text = `${block.text ?? ""}${event.delta ?? ""}`;
		message.content[event.contentIndex] = block;
		return {
			type: "text_delta",
			contentIndex: event.contentIndex,
			delta: event.delta ?? "",
			partial: cloneJson(message),
		};
	}
	if (event.type === "text_end") {
		const block = message.content[event.contentIndex] ?? { type: "text", text: "" };
		return {
			type: "text_end",
			contentIndex: event.contentIndex,
			content: block.text ?? "",
			partial: cloneJson(message),
		};
	}
	if (event.type === "thinking_start") {
		message.content[event.contentIndex] = { type: "thinking", thinking: "" };
		return { type: "thinking_start", contentIndex: event.contentIndex, partial: cloneJson(message) };
	}
	if (event.type === "thinking_delta") {
		const block = message.content[event.contentIndex] ?? { type: "thinking", thinking: "" };
		block.thinking = `${block.thinking ?? ""}${event.delta ?? ""}`;
		message.content[event.contentIndex] = block;
		return {
			type: "thinking_delta",
			contentIndex: event.contentIndex,
			delta: event.delta ?? "",
			partial: cloneJson(message),
		};
	}
	if (event.type === "thinking_end") {
		const block = message.content[event.contentIndex] ?? { type: "thinking", thinking: "" };
		return {
			type: "thinking_end",
			contentIndex: event.contentIndex,
			content: block.thinking ?? "",
			partial: cloneJson(message),
		};
	}
	if (event.type === "toolcall_start") {
		message.content[event.contentIndex] = {
			type: "toolCall",
			id: event.id,
			name: event.toolName,
			arguments: {},
			partialJson: "",
		};
		return { type: "toolcall_start", contentIndex: event.contentIndex, partial: cloneJson(message) };
	}
	if (event.type === "toolcall_delta") {
		const block = message.content[event.contentIndex];
		if (block) block.partialJson = `${block.partialJson ?? ""}${event.delta ?? ""}`;
		return {
			type: "toolcall_delta",
			contentIndex: event.contentIndex,
			delta: event.delta ?? "",
			partial: cloneJson(message),
		};
	}
	if (event.type === "toolcall_end") {
		const block = message.content[event.contentIndex];
		if (block) {
			try {
				block.arguments = JSON.parse(block.partialJson || "{}");
			} catch {
				block.arguments = {};
			}
			delete block.partialJson;
		}
		return {
			type: "toolcall_end",
			contentIndex: event.contentIndex,
			toolCall: block,
			partial: cloneJson(message),
		};
	}
	if (event.type === "error") {
		message.stopReason = event.reason ?? "error";
		message.errorMessage = event.errorMessage ?? "Provider call failed.";
		message.usage = normalizeUsage(event.usage);
		return { type: "error", reason: message.stopReason, error: cloneJson(message) };
	}
	if (event.type === "done") {
		message.stopReason = event.reason ?? "stop";
		message.usage = normalizeUsage(event.usage);
		return { type: "done", reason: message.stopReason, message: cloneJson(message) };
	}
	return { ...event, partial: cloneJson(message) };
}

export function buildReplayStream(events: Record<string, any>[]) {
	const message: Record<string, any> = {
		role: "assistant",
		content: [],
		stopReason: "stop",
		usage: { inputTokens: 0, outputTokens: 0, totalTokens: 0 },
	};
	let done = false;
	let finalEvent: Record<string, any> | undefined;
	const normalized = events.map((event) => normalizeAssistantEvent(event, message));
	return {
		async *[Symbol.asyncIterator]() {
			for (const event of normalized) {
				finalEvent = event;
				yield event;
			}
			done = true;
		},
		async result() {
			if (finalEvent?.type === "error") return finalEvent.error;
			if (finalEvent?.message) return finalEvent.message;
			if (!done) {
				for await (const _event of this) {
					void _event;
				}
			}
			if (finalEvent?.type === "error") return finalEvent.error;
			return finalEvent?.message ?? message;
		},
	};
}
