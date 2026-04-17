import assert from "node:assert/strict";
import { access, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { gzipSync } from "node:zlib";

import type { Settings } from "../../../src/settings.ts";
import { buildSnapshotStore } from "../../../src/snapshot_store.ts";

import { initializeWorkflowState } from "../../../src/pi/activities/initialize.ts";

function buildSettings(): Settings {
	return {
		healthPort: 8080,
		temporalAddress: "temporal.example:7233",
		temporalNamespace: "default",
		piKernelTemporalTaskQueue: "dari-pi-kernel",
		piWorkflowSnapshotStoreBackend: "memory",
	};
}

function buildTarHeader(
	name: string,
	kind: "file" | "directory",
	size: number,
) {
	const header = Buffer.alloc(512, 0);
	writeTarString(header, 0, 100, name);
	writeTarOctal(header, 100, 8, kind === "directory" ? 0o755 : 0o644);
	writeTarOctal(header, 108, 8, 0);
	writeTarOctal(header, 116, 8, 0);
	writeTarOctal(header, 124, 12, size);
	writeTarOctal(header, 136, 12, 0);
	header.fill(0x20, 148, 156);
	header[156] = kind === "directory" ? "5".charCodeAt(0) : "0".charCodeAt(0);
	writeTarString(header, 257, 6, "ustar");
	writeTarString(header, 263, 2, "00");
	const checksum = header.reduce((sum, value) => sum + value, 0);
	writeTarOctal(header, 148, 8, checksum);
	return header;
}

function writeTarString(
	buffer: Buffer,
	offset: number,
	length: number,
	value: string,
) {
	buffer.write(value, offset, Math.min(length, Buffer.byteLength(value)), "utf-8");
}

function writeTarOctal(
	buffer: Buffer,
	offset: number,
	length: number,
	value: number,
) {
	const encoded = value.toString(8).padStart(length - 2, "0");
	buffer.write(`${encoded}\0 `, offset, length, "ascii");
}

function buildTarGzWithDirectoryEntries(
	fileContent = "---\nname: review\ndescription: Review code changes.\n---\nUse this skill.\n",
) {
	const encodedFileContent = Buffer.from(fileContent, "utf-8");
	const chunks = [
		buildTarHeader("skills/", "directory", 0),
		buildTarHeader("skills/review/", "directory", 0),
		buildTarHeader("skills/review/SKILL.md", "file", encodedFileContent.length),
		encodedFileContent,
		Buffer.alloc((512 - (encodedFileContent.length % 512)) % 512, 0),
		Buffer.alloc(1024, 0),
	];
	return gzipSync(Buffer.concat(chunks));
}

test("pi_initialize_workflow_state applies llm manifest config to the captured model", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());

	const initialized = await initializeWorkflowState(
		{
			session_id: "sess_123",
			message_id: "msg_123",
			attempt: 1,
			llm_config_json: {
				model: "o3-mini",
				base_url: "https://openai-compatible.example/v1",
				api_key_secret: "COMPAT_API_KEY",
			},
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.provider, "openai");
	assert.equal(model.id, "o3-mini");
	assert.equal(model.api, "openai-responses");
	assert.equal(model.baseUrl, "https://openai-compatible.example/v1");
	assert.deepEqual(model.input, ["text"]);
});

test("pi_initialize_workflow_state defaults unknown OpenAI-compatible model ids to text-only input", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());

	const initialized = await initializeWorkflowState(
		{
			session_id: "sess_vision",
			message_id: "msg_vision",
			attempt: 1,
			llm_config_json: {
				model: "custom-vision-deployment",
				base_url: "https://openai-compatible.example/v1",
				api_key_secret: "COMPAT_API_KEY",
			},
			message_parts: [{ type: "text", text: "hello" }],
			version_runtime_metadata_json: null,
		},
		snapshotStore,
	);
	const snapshot = await snapshotStore.readSnapshot(initialized.state.snapshot_ref);
	const model = snapshot.environment.model as Record<string, unknown>;

	assert.equal(model.id, "custom-vision-deployment");
	assert.deepEqual(model.input, ["text"]);
});

test("pi_initialize_workflow_state accepts projected skill archives with directory members", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const parentRoot = await mkdtemp(join(tmpdir(), "dari-projected-skills-parent-"));
	const projectedRoot = join(parentRoot, "ver_skill_test");
	try {
		const initialized = await initializeWorkflowState(
			{
				session_id: "sess_skill_test",
				message_id: "msg_skill_test",
				attempt: 1,
				message_parts: [{ type: "text", text: "hello" }],
				version_runtime_metadata_json: null,
				manifest_json: {
					skills: [
						{
							name: "review",
							source_path: "skills/review",
							skill_file: "skills/review/SKILL.md",
							description: "Review code changes.",
						},
					],
				},
				projected_skills_archive_base64: buildTarGzWithDirectoryEntries().toString(
					"base64",
				),
				projected_skills_root: projectedRoot,
			},
			snapshotStore,
		);
		const snapshot = await snapshotStore.readSnapshot(
			initialized.state.snapshot_ref,
		);
		const skills = snapshot.environment.skills as Array<Record<string, unknown>>;
		const skillPath = join(projectedRoot, "skills", "review", "SKILL.md");

		assert.equal(skills.length, 1);
		assert.equal(skills[0]?.location, skillPath);
		assert.equal(
			await readFile(skillPath, "utf-8"),
			"---\nname: review\ndescription: Review code changes.\n---\nUse this skill.\n",
		);
		await access(join(projectedRoot, ".ready"));
	} finally {
		await rm(parentRoot, { recursive: true, force: true });
	}
});

test("pi_initialize_workflow_state preserves disable-model-invocation on projected skills", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const parentRoot = await mkdtemp(join(tmpdir(), "dari-projected-skills-parent-"));
	const projectedRoot = join(parentRoot, "ver_skill_disable_model_test");
	try {
		const initialized = await initializeWorkflowState(
			{
				session_id: "sess_skill_disable_model_test",
				message_id: "msg_skill_disable_model_test",
				attempt: 1,
				message_parts: [{ type: "text", text: "hello" }],
				version_runtime_metadata_json: null,
				manifest_json: {
					skills: [
						{
							name: "review",
							source_path: "skills/review",
							skill_file: "skills/review/SKILL.md",
							description: "Review code changes.",
							disable_model_invocation: true,
						},
					],
				},
				projected_skills_archive_base64: buildTarGzWithDirectoryEntries(
					"---\nname: review\ndescription: Review code changes.\ndisable-model-invocation: true\n---\nUse this skill.\n",
				).toString("base64"),
				projected_skills_root: projectedRoot,
			},
			snapshotStore,
		);
		const snapshot = await snapshotStore.readSnapshot(
			initialized.state.snapshot_ref,
		);
		const skills = snapshot.environment.skills as Array<Record<string, unknown>>;

		assert.equal(skills.length, 1);
		assert.equal(skills[0]?.disableModelInvocation, true);
	} finally {
		await rm(parentRoot, { recursive: true, force: true });
	}
});

test("pi_initialize_workflow_state tolerates concurrent projected skill extraction", async () => {
	const snapshotStore = buildSnapshotStore(buildSettings());
	const parentRoot = await mkdtemp(join(tmpdir(), "dari-projected-skills-parent-"));
	const projectedRoot = join(parentRoot, "ver_skill_concurrency_test");
	const encodedArchive = buildTarGzWithDirectoryEntries(
		"---\nname: review\ndescription: Review code changes.\n---\nConcurrent extraction test.\n",
	).toString("base64");
	try {
		const initialized = await Promise.all(
			Array.from({ length: 3 }, (_, index) =>
				initializeWorkflowState(
					{
						session_id: `sess_skill_concurrency_test_${index}`,
						message_id: `msg_skill_concurrency_test_${index}`,
						attempt: 1,
						message_parts: [{ type: "text", text: `hello ${index}` }],
						version_runtime_metadata_json: null,
						manifest_json: {
							skills: [
								{
									name: "review",
									source_path: "skills/review",
									skill_file: "skills/review/SKILL.md",
									description: "Review code changes.",
								},
							],
						},
						projected_skills_archive_base64: encodedArchive,
						projected_skills_root: projectedRoot,
					},
					snapshotStore,
				),
			),
		);
		const skillPath = join(projectedRoot, "skills", "review", "SKILL.md");

		assert.equal(initialized.length, 3);
		await access(join(projectedRoot, ".ready"));
		assert.equal(
			await readFile(skillPath, "utf-8"),
			"---\nname: review\ndescription: Review code changes.\n---\nConcurrent extraction test.\n",
		);
	} finally {
		await rm(parentRoot, { recursive: true, force: true });
	}
});
