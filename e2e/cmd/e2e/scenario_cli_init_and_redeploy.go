package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
)

func testCLIInitAndRedeploy(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("04_cli_init_and_redeploy")
	projectDir := filepath.Join(env.tempDir, "generated", "init-redeploy-agent")

	initResponse, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "init.json"),
		"init", projectDir,
		"--name", "init-redeploy-agent",
		"--skill", "audit",
	)
	if err != nil {
		return err
	}
	for _, path := range []string{"dari.yml", "prompts/system.md", "tools/repo_search/tool.ts", "skills/audit/SKILL.md"} {
		if !arrayIncludesString(valueAt(initResponse, "data", "written_files"), path) {
			return fmt.Errorf("dari init did not report generated file %s: %s", path, compactJSON(initResponse))
		}
		if _, err := os.Stat(filepath.Join(projectDir, filepath.FromSlash(path))); err != nil {
			return fmt.Errorf("generated file %s was not written: %w", path, err)
		}
	}

	firstDeploy, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "deploy-first.json"), "deploy", "--quiet", projectDir)
	if err != nil {
		return err
	}
	agentID := firstString(firstDeploy, []string{"data", "agent_id"}, []string{"data", "id"})
	firstVersionID := firstString(firstDeploy, []string{"data", "version_id"}, []string{"data", "active_version_id"})
	if agentID == "" || firstVersionID == "" {
		return fmt.Errorf("first deploy response did not include agent/version ids: %s", compactJSON(firstDeploy))
	}

	systemPrompt := filepath.Join(projectDir, "prompts", "system.md")
	if err := appendTextFile(systemPrompt, "\nE2E redeploy marker.\n"); err != nil {
		return err
	}
	secondDeploy, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "deploy-second.json"),
		"deploy", "--quiet", "--agent-id", agentID, projectDir,
	)
	if err != nil {
		return err
	}
	secondVersionID := firstString(secondDeploy, []string{"data", "version_id"}, []string{"data", "active_version_id"})
	if secondVersionID == "" || secondVersionID == firstVersionID {
		return fmt.Errorf("second deploy did not publish a new version: %s", compactJSON(secondDeploy))
	}

	versions, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "versions.json"), "agent", "versions", agentID)
	if err != nil {
		return err
	}
	if !arrayHasObjectWithFields(valueAt(versions, "data", "versions"), map[string]any{"id": firstVersionID}) {
		return fmt.Errorf("version list did not include first version: %s", compactJSON(versions))
	}
	if !arrayHasObjectWithFields(valueAt(versions, "data", "versions"), map[string]any{"id": secondVersionID, "is_active": true}) {
		return fmt.Errorf("version list did not mark second version active: %s", compactJSON(versions))
	}

	status, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "status.json"), "agent", "status", projectDir, "--agent-id", agentID)
	if err != nil {
		return err
	}
	if !boolAt(status, "data", "up_to_date") || stringAt(status, "data", "active_version_id") != secondVersionID {
		return fmt.Errorf("agent status did not match the redeployed bundle: %s", compactJSON(status))
	}
	return nil
}
