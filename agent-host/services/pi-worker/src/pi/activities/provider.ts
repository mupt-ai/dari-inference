import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { relative, resolve } from "node:path";

import { Storage } from "@google-cloud/storage";
import pg from "pg";
import { complete, getModel, type Api, type Context, type Model, type ProviderStreamOptions } from "@mariozechner/pi-ai";

import type { Settings } from "../../settings.ts";
import type { PiProviderCallRequest, PiProviderCallResult } from "../contracts.ts";

const OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1";
const DEFAULT_PROVIDER = "openrouter";
const DEFAULT_API = "openai-completions";

export async function runProviderCall(
	sessionId: string,
	messageId: string,
	request: PiProviderCallRequest,
	settings: Pick<Settings, "dariManagedOpenrouterApiKey" | "piRunnerTimeoutSeconds" | "piProviderObjectStoreBackend" | "piProviderObjectStoreBucket" | "piProviderObjectStoreFilesystemRoot" | "databaseUrl" | "databaseHost" | "databasePort" | "databaseName" | "databaseUser" | "databasePassword">,
): Promise<PiProviderCallResult> {
	const model = buildModel(request.model_json);
	const context = await hydrateImageInputs(buildContext(request.context_json), settings);
	const options = buildOptions(request.options_json, settings);
	const startedAt = new Date();
	const message = await complete(model, context, options);
	const endedAt = new Date();
	await recordOpenRouterCostEvent({ sessionId, messageId, message, managed: true, startedAt, endedAt, settings });
	if (request.kind === "compaction") {
		return { kind: "raw_result", result_json: message as any };
	}
	return { kind: "assistant_message", message_json: message as any };
}

type CostSettings = Pick<Settings, "databaseUrl" | "databaseHost" | "databasePort" | "databaseName" | "databaseUser" | "databasePassword">;

let pool: pg.Pool | undefined;

async function recordOpenRouterCostEvent(input: {
	sessionId: string;
	messageId: string;
	message: any;
	managed: boolean;
	startedAt: Date;
	endedAt: Date;
	settings: CostSettings;
}): Promise<void> {
	const usage = input.message?.usage;
	const cost = usage?.cost;
	if (!usage || !cost || typeof cost.total !== "number") return;
	const db = getPool(input.settings);
	if (!db) return;
	try {
		const attribution = await db.query(
			`select organization_id, agent_id, version_id from sessions where id = $1`,
			[input.sessionId],
		);
		const row = attribution.rows[0];
		if (!row) return;
		await db.query(
			`insert into cost_events (
				id, organization_id, agent_id, version_id, session_id, message_id,
				event_kind, provider, managed, provider_request_id, model,
				input_tokens, cached_input_tokens, reasoning_tokens, output_tokens,
				input_cost_usd, cached_input_cost_usd, reasoning_cost_usd, output_cost_usd, total_cost_usd,
				started_at, ended_at, metadata_json
			) values (
				$1, $2, $3, $4, $5, $6,
				'openrouter_llm_call', 'openrouter', $7, $8, $9,
				$10, $11, $12, $13,
				$14, $15, $16, $17, $18,
				$19, $20, $21
			)`,
			[
				`cost_${randomUUID().replace(/-/g, "")}`,
				row.organization_id ?? null,
				row.agent_id ?? null,
				row.version_id ?? null,
				input.sessionId,
				input.messageId,
				input.managed,
				optionalString(input.message.responseId) ?? null,
				optionalString(input.message.model) ?? null,
				optionalInteger(usage.input),
				optionalInteger(usage.cacheRead),
				0,
				optionalInteger(usage.output),
				optionalNumber(cost.input),
				optionalNumber(cost.cacheRead),
				0,
				optionalNumber(cost.output),
				cost.total,
				input.startedAt,
				input.endedAt,
				{
					api: optionalString(input.message.api),
					provider: optionalString(input.message.provider),
				},
			],
		);
	} catch (error) {
		console.warn("cost_tracking.openrouter_record_failed", {
			session_id: input.sessionId,
			message_id: input.messageId,
			error: error instanceof Error ? error.message : String(error),
		});
	}
}

function getPool(settings: CostSettings): pg.Pool | undefined {
	if (pool) return pool;
	if (settings.databaseUrl) {
		pool = new pg.Pool({ connectionString: settings.databaseUrl });
		return pool;
	}
	if (!settings.databaseHost || !settings.databaseName || !settings.databaseUser) return undefined;
	pool = new pg.Pool({
		host: settings.databaseHost,
		port: settings.databasePort,
		database: settings.databaseName,
		user: settings.databaseUser,
		password: settings.databasePassword,
	});
	return pool;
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
	const messages = Array.isArray(contextJson.messages) ? contextJson.messages : [];
	return {
		systemPrompt: optionalString(contextJson.systemPrompt),
		messages: messages as any,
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
