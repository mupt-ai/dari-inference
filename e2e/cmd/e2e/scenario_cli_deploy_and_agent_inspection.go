package main

import (
	"bytes"
	"context"
	"fmt"
	"os"
	"path/filepath"
)

func testCLIDeployAndAgentInspection(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("01_cli_deploy_and_agent_inspection")
	deployArtifact := filepath.Join(artifactDir, "deploy.json")
	deploy, err := env.deployBundle(ctx, filepath.Join(env.repoRoot, "dari-dev-examples", "hello-pi"), "hello-pi-example", deployArtifact)
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	versionID := firstString(deploy, []string{"data", "version_id"}, []string{"data", "active_version_id"})
	if agentID == "" || versionID == "" {
		return fmt.Errorf("deploy response did not include agent_id and version_id: %s", compactJSON(deploy))
	}

	agents, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "agents.json"), "agent", "list")
	if err != nil {
		return err
	}
	if !arrayHasObjectWithFields(valueAt(agents, "data", "agents"), map[string]any{"id": agentID, "name": "hello-pi"}) {
		return fmt.Errorf("deployed hello-pi agent was not listed: %s", compactJSON(agents))
	}

	versions, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "versions.json"), "agent", "versions", agentID)
	if err != nil {
		return err
	}
	if stringAt(versions, "data", "agent", "id") != agentID {
		return fmt.Errorf("version list response has wrong agent: %s", compactJSON(versions))
	}
	if !arrayHasObjectWithFields(valueAt(versions, "data", "versions"), map[string]any{"id": versionID, "is_active": true}) {
		return fmt.Errorf("published version was not listed as active: %s", compactJSON(versions))
	}

	versionShow, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "version-show.json"), "agent", "version", "show", agentID, versionID)
	if err != nil {
		return err
	}
	if stringAt(versionShow, "data", "version", "id") != versionID ||
		stringAt(versionShow, "data", "version", "agent_id") != agentID ||
		stringAt(versionShow, "data", "agent", "id") != agentID {
		return fmt.Errorf("version show did not return the deployed version: %s", compactJSON(versionShow))
	}

	versionFiles, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "version-files.json"), "agent", "version", "files", agentID, versionID)
	if err != nil {
		return err
	}
	if !filesInclude(versionFiles, "dari.yml") {
		return fmt.Errorf("version bundle did not include dari.yml: %s", compactJSON(versionFiles))
	}
	if !filesInclude(versionFiles, "prompts/system.md") {
		return fmt.Errorf("version bundle did not include prompts/system.md: %s", compactJSON(versionFiles))
	}

	dariYML, err := env.runDari(ctx, "agent", "version", "cat", agentID, versionID, "dari.yml")
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(artifactDir, "dari.yml"), dariYML, 0o644); err != nil {
		return err
	}
	if !bytes.Contains(dariYML, []byte("name: hello-pi")) || !bytes.Contains(dariYML, []byte("harness: pi")) {
		return fmt.Errorf("version cat did not return the hello-pi manifest: %s", string(dariYML))
	}

	status, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "status.json"), "agent", "status", filepath.Join(env.tempDir, "bundles", "hello-pi-example"), "--agent-id", agentID)
	if err != nil {
		return err
	}
	if stringAt(status, "data", "agent_id") != agentID || !boolAt(status, "data", "up_to_date") {
		return fmt.Errorf("agent status did not report the deployed bundle as up_to_date: %s", compactJSON(status))
	}
	return nil
}
