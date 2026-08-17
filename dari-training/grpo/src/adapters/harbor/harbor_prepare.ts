import { existsSync } from "node:fs";
import { mkdir, readFile, rm } from "node:fs/promises";
import { join } from "node:path";

import type { SandboxTestResult } from "../../agent/types.js";
import { loadTaskBundle, type ResolvedTaskBundle } from "../../tasks/bundle.js";
import { writeTextAtomically } from "../../storage/json.js";
import { runCommand } from "../../utils/process.js";
import { HARBOR_WORKDIR } from "./defaults.js";

const HARBOR_REWARD_MARKER = "HARBOR_REWARD_JSON ";

/**
 * Materializes one Harbor task as a standard task bundle: the extracted repo
 * for upload, the engineer instruction as the prompt, and a self-contained
 * verify script that replays the official Harbor verifier inside the task
 * sandbox. Reuse is keyed on the verify script and runtime image matching
 * what would be regenerated.
 */
export async function prepareHarborTaskBundle(options: {
  taskId: string;
  sourceDir: string;
  preparedDir: string;
  imageId: string;
}): Promise<ResolvedTaskBundle> {
  const manifestPath = join(options.preparedDir, "task-bundle.json");
  const verifyScript = await buildHarborVerifyScript(options.sourceDir);
  const prompt = harborPrompt(await readFile(join(options.sourceDir, "instruction.md"), "utf8"));

  if (existsSync(manifestPath)) {
    try {
      const candidate = await loadTaskBundle(manifestPath);
      if (
        candidate.runtime.image === options.imageId &&
        candidate.runtime.workdir === HARBOR_WORKDIR &&
        candidate.verifyScript === verifyScript &&
        candidate.prompt === prompt
      ) {
        return candidate;
      }
    } catch {
      // Unreadable bundles are rebuilt below.
    }
  }
  // Rebuild from a clean slate even when no manifest survived: a crash midway
  // through a previous extraction leaves partial repo contents that the
  // manifest-last write ordering cannot vouch for.
  await rm(options.preparedDir, { recursive: true, force: true });

  const repoDir = join(options.preparedDir, "repo");
  await mkdir(repoDir, { recursive: true });
  await runCommand("tar", ["-xzf", join(options.sourceDir, "environment", "repo.tar.gz"), "-C", repoDir], {
    timeoutMs: 300_000,
  });
  await writeTextAtomically(join(options.preparedDir, "prompt.md"), prompt);
  await writeTextAtomically(join(options.preparedDir, "verify.sh"), verifyScript);
  await writeTextAtomically(
    manifestPath,
    `${JSON.stringify(
      {
        schemaVersion: 1,
        id: options.taskId,
        repoDir: "repo",
        promptFile: "prompt.md",
        verifyFile: "verify.sh",
        runtime: { image: options.imageId, workdir: HARBOR_WORKDIR },
      },
      null,
      2,
    )}\n`,
  );
  return await loadTaskBundle(manifestPath);
}

function harborPrompt(instruction: string): string {
  return [
    "You are working on the repository checked out at /app.",
    "Complete the engineering request below by editing the repository in place.",
    "Leave your changes in the working tree; do not commit them. A held-out",
    "verifier will collect your diff against the base commit and run tests you",
    "cannot see, so solve the request itself rather than guessing at tests.",
    "",
    "<request>",
    instruction.trim(),
    "</request>",
    "",
  ].join("\n");
}

/**
 * The verify script replays the official Harbor flow in the agent sandbox:
 * collect the agent diff via the tamper-resistant base.git, reset /app to the
 * base commit, hand ownership to the verifier user, then run the official
 * `tests/test.sh` byte-for-byte (it applies the agent patch and the held-out
 * test patch, runs the fail-to-pass test twice, and writes reward.json). The
 * held-out test artifacts enter the sandbox only through this script, after
 * the agent's turns have ended.
 */
async function buildHarborVerifyScript(sourceDir: string): Promise<string> {
  const testSh = await readFile(join(sourceDir, "tests", "test.sh"));
  const testPatch = await readFile(join(sourceDir, "tests", "test.patch"));
  return [
    "#!/bin/bash",
    // Any prep failure (patch collection, tree reset, test delivery) must
    // surface as an infrastructure error the grader rejects, never as a
    // reward-0 label: the official verifier may only run against a clean,
    // fully reset /app.
    "set -euo pipefail",
    `trap 'echo "${HARBOR_REWARD_MARKER.trim()} {\\"error\\":\\"verify_prep_failed\\"}"; exit 1' ERR`,
    "export HOME=/root",
    "cd /app",
    "mkdir -p /tests /logs/verifier",
    `printf '%s' '${testPatch.toString("base64")}' | base64 -d > /tests/test.patch`,
    `printf '%s' '${testSh.toString("base64")}' | base64 -d > /tests/test.sh`,
    "chmod 700 /tests && chmod 600 /tests/test.patch && chmod +x /tests/test.sh",
    "id verifier >/dev/null 2>&1 || useradd --create-home --shell /bin/bash verifier",
    "BASE_GIT=/opt/selfbench/base.git",
    `if [ ! -d "$BASE_GIT" ]; then echo '${HARBOR_REWARD_MARKER.trim()} {"error":"missing_base_git"}'; exit 1; fi`,
    'git --git-dir="$BASE_GIT" --work-tree=/app add -A',
    'git --git-dir="$BASE_GIT" --work-tree=/app diff --cached --binary HEAD > /opt/selfbench/agent.patch',
    'git --git-dir="$BASE_GIT" --work-tree=/app reset --hard -q HEAD',
    'git --git-dir="$BASE_GIT" --work-tree=/app clean -fdq',
    "chown -R verifier:verifier /app /opt/uv-cache 2>/dev/null || true",
    // The official script manages its own failures and always writes
    // reward.json; from here on the explicit checks below are the contract.
    "trap - ERR",
    "set +e",
    "bash /tests/test.sh",
    `if [ ! -f /logs/verifier/reward.json ]; then echo '${HARBOR_REWARD_MARKER.trim()} {"error":"missing_reward_json"}'; exit 1; fi`,
    `echo "${HARBOR_REWARD_MARKER}$(cat /logs/verifier/reward.json)"`,
    'exit "$(jq -r "if .reward == 1 then 0 else 1 end" /logs/verifier/reward.json)"',
    "",
  ].join("\n");
}

/**
 * Grades the Harbor verifier transcript. Only the reward.json echoed on the
 * marker line is trusted; a transcript without it (or with an infrastructure
 * error marker) throws so the trajectory becomes test_error rather than an
 * unproven failure label.
 */
export function harborTestGrader(): (result: SandboxTestResult) => Promise<boolean> {
  return async (result) => {
    const line = `${result.stdout}\n${result.stderr}`
      .split(/\r?\n/)
      .reverse()
      .find((candidate) => candidate.startsWith(HARBOR_REWARD_MARKER));
    if (line === undefined) {
      throw new Error("Harbor verifier produced no reward marker in the test transcript");
    }
    const parsed = JSON.parse(line.slice(HARBOR_REWARD_MARKER.length)) as Record<string, unknown>;
    if (typeof parsed["error"] === "string") {
      throw new Error(`Harbor verifier failed before grading: ${parsed["error"]}`);
    }
    if (parsed["reward"] !== 0 && parsed["reward"] !== 1) {
      throw new Error("Harbor verifier reward.json has no 0/1 reward field");
    }
    return parsed["reward"] === 1;
  };
}
