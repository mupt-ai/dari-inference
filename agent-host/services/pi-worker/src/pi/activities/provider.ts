import { readFile } from "node:fs/promises";
import { relative, resolve } from "node:path";

import { Storage } from "@google-cloud/storage";
import { complete, getModel, type Api, type Context, type Model, type ProviderStreamOptions } from "@mariozechner/pi-ai";

import type { Settings } from "../../settings.ts";
import type { PiProviderCallRequest, PiProviderCallResult } from "../contracts.ts";

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
const DEFAULT_PROVIDER = "openrouter";
const DEFAULT_API = "openai-completions";

export async function runProviderCall(
	_sessionId: string,
	_messageId: string,
	request: PiProviderCallRequest,
	settings: Pick<Settings, "dariManagedOpenrouterApiKey" | "piRunnerTimeoutSeconds" | "piProviderObjectStoreBackend" | "piProviderObjectStoreBucket" | "piProviderObjectStoreFilesystemRoot">,
): Promise<PiProviderCallResult> {
	const model = buildModel(request.model_json);
	const context = await hydrateImageInputs(buildContext(request.context_json), settings);
	const options = buildOptions(request.options_json, settings);
	const startedAt = new Date();
	const message = await complete(model, context, options);
	const endedAt = new Date();
	const cost = buildOpenRouterCost(message, model.id, startedAt, endedAt);
	if (request.kind === "compaction") {
		return { kind: "raw_result", result_json: message as any, cost_json: cost };
	}
	return { kind: "assistant_message", message_json: message as any, cost_json: cost };
}

function buildOpenRouterCost(message: any, requestModelId: string, startedAt: Date, endedAt: Date) {
	const usage = message?.usage;
	const cost = usage?.cost;
	if (!usage || !cost || typeof cost.total !== "number") return null;
	return {
		provider: "openrouter" as const,
		model: optionalString(message.model) ?? requestModelId,
		input_tokens: optionalInteger(usage.input) ?? 0,
		cached_input_tokens: optionalInteger(usage.cacheRead) ?? 0,
		reasoning_tokens: 0,
		output_tokens: optionalInteger(usage.output) ?? 0,
		total_cost_usd: String(cost.total),
		started_at: startedAt.toISOString(),
		ended_at: endedAt.toISOString(),
		provider_request_id: optionalString(message.responseId) ?? null,
		input_cost_usd: optionalCostString(cost.input),
		cached_input_cost_usd: optionalCostString(cost.cacheRead),
		reasoning_cost_usd: "0",
		output_cost_usd: optionalCostString(cost.output),
		metadata_json: {
			api: optionalString(message.api),
			provider: optionalString(message.provider),
		},
	};
}

function buildModel(modelJson: Record<string, unknown>): Model<Api> {
	const id = requireString(modelJson.id, "model_json.id");
	const provider = optionalString(modelJson.provider) ?? inferProvider(modelJson);
	const registered = getModel(provider as any, id as any) as Model<Api> | undefined;
	const api = optionalString(modelJson.api) ?? registered?.api ?? DEFAULT_API;
	return {
		...(registered ?? {}),
		id,
		name: optionalString(modelJson.name) ?? registered?.name ?? id,
		api,
		provider,
		baseUrl: optionalString(modelJson.baseUrl) ?? registered?.baseUrl ?? OPENROUTER_BASE_URL,
		reasoning: optionalBoolean(modelJson.reasoning) ?? registered?.reasoning ?? false,
		input: coerceInput(modelJson.input) ?? registered?.input ?? ["text"],
		cost: coerceCost(modelJson.cost) ?? registered?.cost ?? { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow: optionalNumber(modelJson.contextWindow) ?? registered?.contextWindow ?? 128_000,
		maxTokens: optionalNumber(modelJson.maxTokens) ?? registered?.maxTokens ?? 16_384,
		headers: coerceStringRecord(modelJson.headers) ?? registered?.headers,
		compat: (modelJson.compat as any) ?? (registered as any)?.compat,
	} as Model<Api>;
}

function buildContext(contextJson: Record<string, unknown>): Context {
	if (!Array.isArray(contextJson.messages)) {
		throw new Error("Expected context_json.messages to be an array.");
	}
	return {
		systemPrompt: optionalString(contextJson.systemPrompt),
		messages: contextJson.messages as any,
		tools: Array.isArray(contextJson.tools) ? (contextJson.tools as any) : undefined,
	};
}

function buildOptions(
	optionsJson: Record<string, unknown>,
	settings: Pick<Settings, "dariManagedOpenrouterApiKey" | "piRunnerTimeoutSeconds">,
): ProviderStreamOptions {
	const apiKey = settings.dariManagedOpenrouterApiKey;
	if (!apiKey) {
		throw new Error("DARI_MANAGED_OPENROUTER_API_KEY is required for PI provider execution.");
	}
	const upstreamOnPayload = typeof optionsJson.onPayload === "function"
		? optionsJson.onPayload as ProviderStreamOptions["onPayload"]
		: undefined;
	return {
		...optionsJson,
		apiKey,
		timeoutMs: settings.piRunnerTimeoutSeconds * 1000,
		maxRetries: 0,
		onPayload: async (payload, model) => {
			const nextPayload = await upstreamOnPayload?.(payload, model);
			return withOpenRouterUsageInclude(nextPayload ?? payload, model);
		},
	};
}

function withOpenRouterUsageInclude(payload: unknown, model: Model<Api>): unknown {
	if (model.provider !== DEFAULT_PROVIDER && !model.baseUrl.includes("openrouter.ai")) {
		return payload;
	}
	if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
		return payload;
	}
	const record = payload as Record<string, unknown>;
	const usage = record.usage;
	return {
		...record,
		usage: {
			...(usage && typeof usage === "object" && !Array.isArray(usage) ? usage : {}),
			include: true,
		},
	};
}

async function hydrateImageInputs(
	context: Context,
	settings: Pick<Settings, "piProviderObjectStoreBackend" | "piProviderObjectStoreBucket" | "piProviderObjectStoreFilesystemRoot">,
): Promise<Context> {
	let hydrated = false;
	const messages = await Promise.all(
		context.messages.map(async (message: any) => {
			if (!Array.isArray(message.content)) return message;
			const content = await Promise.all(
				message.content.map(async (part: any) => {
					if (!part || typeof part !== "object" || part.type !== "image" || typeof part.data === "string") {
						return part;
					}
					const bucket = optionalString(part.bucket) ?? settings.piProviderObjectStoreBucket;
					const storageKey = optionalString(part.storageKey) ?? optionalString(part.storage_key);
					if (!bucket || !storageKey || !optionalString(part.mimeType)) return part;
					hydrated = true;
					return {
						...part,
						data: (await readObjectBytes(bucket, storageKey, settings)).toString("base64"),
					};
				}),
			);
			return { ...message, content };
		}),
	);
	return hydrated ? { ...context, messages } : context;
}

async function readObjectBytes(
	bucket: string,
	objectKey: string,
	settings: Pick<Settings, "piProviderObjectStoreBackend" | "piProviderObjectStoreFilesystemRoot">,
): Promise<Buffer> {
	if (settings.piProviderObjectStoreBackend === "filesystem") {
		const root = resolve(settings.piProviderObjectStoreFilesystemRoot);
		const path = resolve(root, bucket, ...objectKey.split("/"));
		const rel = relative(root, path);
		if (rel === "" || rel === "." || rel.startsWith("..")) {
			throw new Error("Invalid provider object-store path.");
		}
		return readFile(path);
	}
	if (settings.piProviderObjectStoreBackend === "gcs") {
		const [payload] = await new Storage().bucket(bucket).file(objectKey).download();
		return payload;
	}
	throw new Error("PI provider execution requires PI_PROVIDER_OBJECT_STORE_BACKEND to hydrate image inputs.");
}

function inferProvider(modelJson: Record<string, unknown>): string {
	const baseUrl = optionalString(modelJson.baseUrl) ?? "";
	if (baseUrl.includes("openrouter.ai")) return DEFAULT_PROVIDER;
	return DEFAULT_PROVIDER;
}

function requireString(value: unknown, label: string): string {
	if (typeof value === "string" && value.length > 0) return value;
	throw new Error(`Expected non-empty string ${label}.`);
}

function optionalString(value: unknown): string | undefined {
	return typeof value === "string" && value.length > 0 ? value : undefined;
}

function optionalBoolean(value: unknown): boolean | undefined {
	return typeof value === "boolean" ? value : undefined;
}

function optionalNumber(value: unknown): number | undefined {
	return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function optionalInteger(value: unknown): number | undefined {
	return Number.isInteger(value) ? value as number : undefined;
}

function optionalCostString(value: unknown): string | null {
	return typeof value === "number" && Number.isFinite(value) ? String(value) : null;
}

function coerceInput(value: unknown): ("text" | "image")[] | undefined {
	if (!Array.isArray(value)) return undefined;
	const input = value.filter((entry): entry is "text" | "image" => entry === "text" || entry === "image");
	return input.length > 0 ? input : undefined;
}

function coerceCost(value: unknown): Model<Api>["cost"] | undefined {
	if (!value || typeof value !== "object") return undefined;
	const record = value as Record<string, unknown>;
	return {
		input: optionalNumber(record.input) ?? 0,
		output: optionalNumber(record.output) ?? 0,
		cacheRead: optionalNumber(record.cacheRead) ?? 0,
		cacheWrite: optionalNumber(record.cacheWrite) ?? 0,
	};
}

function coerceStringRecord(value: unknown): Record<string, string> | undefined {
	if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
	const output: Record<string, string> = {};
	for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
		if (typeof entry === "string") output[key] = entry;
	}
	return Object.keys(output).length > 0 ? output : undefined;
}
