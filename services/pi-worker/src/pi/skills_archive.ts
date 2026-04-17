import { randomUUID } from "node:crypto";
import { access, mkdir, rename, rm, writeFile } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, resolve } from "node:path";
import { gunzipSync } from "node:zlib";

import {
	PROJECTED_LOCK_POLL_MS,
	PROJECTED_LOCK_TIMEOUT_MS,
	PROJECTED_READY_MARKER,
	requireObject,
	requireString,
} from "./internal.ts";

export async function materializeProjectedSkills(
	manifestJson: unknown,
	projectedSkillsArchiveBase64: string | null,
	projectedSkillsRoot: string | null,
) {
	const skillPaths = buildProjectedSkillPaths(manifestJson, projectedSkillsRoot);
	if (skillPaths.length === 0) {
		return [];
	}
	if (!projectedSkillsArchiveBase64 || !projectedSkillsRoot) {
		throw new Error(
			"Projected skills require projected_skills_archive_base64 and projected_skills_root.",
		);
	}
	await extractProjectedSkillsArchiveAtomically(
		projectedSkillsArchiveBase64,
		projectedSkillsRoot,
	);
	return skillPaths;
}

function buildProjectedSkillPaths(
	manifestJson: unknown,
	projectedSkillsRoot: string | null,
) {
	if (!manifestJson || typeof manifestJson !== "object") {
		return [] as string[];
	}
	const manifest = requireObject(manifestJson, "manifest_json");
	const skills = manifest.skills;
	if (!Array.isArray(skills) || skills.length === 0) {
		return [] as string[];
	}
	if (!projectedSkillsRoot) {
		throw new Error("Manifest skills require projected_skills_root.");
	}
	if (!isAbsolute(projectedSkillsRoot)) {
		throw new Error("projected_skills_root must be an absolute path.");
	}
	const normalized: string[] = [];
	for (const item of skills) {
		const skill = requireObject(item, "manifest_skill");
		const skillFile = normalizeSkillFilePath(skill.skill_file);
		const fullPath = resolve(projectedSkillsRoot, skillFile);
		if (!normalized.includes(fullPath)) {
			normalized.push(fullPath);
		}
	}
	return normalized;
}

async function extractProjectedSkillsArchiveAtomically(
	projectedSkillsArchiveBase64: string,
	projectedSkillsRoot: string,
) {
	if (!isAbsolute(projectedSkillsRoot)) {
		throw new Error("projected_skills_root must be an absolute path.");
	}
	const readyMarker = join(projectedSkillsRoot, PROJECTED_READY_MARKER);
	if (await pathExists(readyMarker)) {
		return;
	}
	const parentDir = dirname(projectedSkillsRoot);
	await mkdir(parentDir, { recursive: true });
	const lockDir = join(parentDir, `.${basename(projectedSkillsRoot)}.lock`);
	const deadline = Date.now() + PROJECTED_LOCK_TIMEOUT_MS;
	while (true) {
		try {
			await mkdir(lockDir);
			break;
		} catch (error) {
			if ((error as NodeJS.ErrnoException).code !== "EEXIST") {
				throw error;
			}
			if (await pathExists(readyMarker)) {
				return;
			}
			if (Date.now() >= deadline) {
				throw new Error(
					`Timed out waiting to materialize projected skills at ${projectedSkillsRoot}.`,
				);
			}
			await sleep(PROJECTED_LOCK_POLL_MS);
		}
	}

	const tempRoot = join(
		parentDir,
		`.${basename(projectedSkillsRoot)}.tmp-${randomUUID()}`,
	);
	try {
		if (await pathExists(readyMarker)) {
			return;
		}
		await rm(tempRoot, { recursive: true, force: true });
		await mkdir(tempRoot, { recursive: true });
		await extractProjectedSkillsArchive(projectedSkillsArchiveBase64, tempRoot);
		await writeFile(join(tempRoot, PROJECTED_READY_MARKER), "ok\n", "utf-8");
		await rm(projectedSkillsRoot, { recursive: true, force: true });
		await rename(tempRoot, projectedSkillsRoot);
	} finally {
		await rm(tempRoot, { recursive: true, force: true });
		await rm(lockDir, { recursive: true, force: true });
	}
}

async function extractProjectedSkillsArchive(
	projectedSkillsArchiveBase64: string,
	targetRoot: string,
) {
	const gzipBytes = decodeBase64(projectedSkillsArchiveBase64);
	const tarBytes = gunzipSync(gzipBytes);
	const resolvedTarget = resolve(targetRoot);
	let offset = 0;
	while (offset + 512 <= tarBytes.length) {
		const header = tarBytes.subarray(offset, offset + 512);
		if (isZeroBlock(header)) {
			break;
		}
		const typeFlag = String.fromCharCode(header[156] || 0);
		const memberPath = normalizeTarMemberPath(
			buildTarMemberPath(header),
			typeFlag,
		);
		const size = parseTarOctal(header.subarray(124, 136), "size");
		const destination = resolve(resolvedTarget, memberPath);
		if (!isWithinRoot(resolvedTarget, destination)) {
			throw new Error(
				`Archive member ${JSON.stringify(memberPath)} would extract outside the target.`,
			);
		}

		const dataStart = offset + 512;
		const dataEnd = dataStart + size;
		if (dataEnd > tarBytes.length) {
			throw new Error(
				`Archive member ${JSON.stringify(memberPath)} overflowed the tar payload.`,
			);
		}
		if (typeFlag === "5") {
			await mkdir(destination, { recursive: true });
		} else {
			await mkdir(dirname(destination), { recursive: true });
			await writeFile(destination, tarBytes.subarray(dataStart, dataEnd));
		}
		offset = dataStart + Math.ceil(size / 512) * 512;
	}
}

function buildTarMemberPath(header: Buffer) {
	const name = readTarString(header.subarray(0, 100));
	const prefix = readTarString(header.subarray(345, 500));
	const combined = prefix ? `${prefix}/${name}` : name;
	if (!combined) {
		throw new Error("Projected skills archive contained an empty member name.");
	}
	return combined;
}

function normalizeTarMemberPath(memberPath: string, typeFlag: string) {
	const normalizedPath =
		typeFlag === "5" ? memberPath.replace(/\/+$/, "") : memberPath;
	if (
		!normalizedPath ||
		normalizedPath.startsWith("/") ||
		normalizedPath
			.split("/")
			.some((part) => part === ".." || part === "" || part === ".")
	) {
		throw new Error(
			`Invalid archive member path ${JSON.stringify(memberPath)}.`,
		);
	}
	if (!["", "\0", "0", "5"].includes(typeFlag)) {
		throw new Error(
			`Archive member ${JSON.stringify(memberPath)} must be a regular file or directory.`,
		);
	}
	return normalizedPath;
}

function normalizeSkillFilePath(value: unknown) {
	const skillFile = requireString(value, "skill_file");
	if (skillFile.startsWith("/")) {
		throw new Error("manifest skill_file must be relative.");
	}
	const parts = skillFile.split("/");
	if (parts.some((part) => part === "" || part === "." || part === "..")) {
		throw new Error("manifest skill_file must not contain '.', '..', or empty segments.");
	}
	if (parts.at(-1) !== "SKILL.md") {
		throw new Error("manifest skill_file must point to SKILL.md.");
	}
	return skillFile;
}

function readTarString(bytes: Buffer) {
	const terminator = bytes.indexOf(0);
	const content = terminator >= 0 ? bytes.subarray(0, terminator) : bytes;
	return content.toString("utf-8").trim();
}

function parseTarOctal(bytes: Buffer, label: string) {
	const raw = readTarString(bytes).replace(/\0/g, "").trim();
	if (!raw) {
		return 0;
	}
	const parsed = Number.parseInt(raw, 8);
	if (!Number.isFinite(parsed) || parsed < 0) {
		throw new Error(`Invalid tar ${label} field.`);
	}
	return parsed;
}

function isZeroBlock(bytes: Buffer) {
	return bytes.every((value) => value === 0);
}

function isWithinRoot(root: string, candidate: string) {
	return candidate === root || candidate.startsWith(`${root}/`);
}

async function pathExists(path: string) {
	try {
		await access(path);
		return true;
	} catch {
		return false;
	}
}

async function sleep(ms: number) {
	await new Promise((resolvePromise) => {
		setTimeout(resolvePromise, ms);
	});
}

function decodeBase64(value: string) {
	if (!/^[A-Za-z0-9+/=\s]+$/.test(value)) {
		throw new Error("projected_skills_archive_base64 must be valid base64.");
	}
	return Buffer.from(value, "base64");
}
