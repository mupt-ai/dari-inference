package main

import (
	"bytes"
	"context"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

func testWorkspaceArchiveBoundaries(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("08_workspace_archive_boundaries")
	deploy, err := env.deployFixtureWithName(ctx, fixtureDeployRequest{
		ArtifactDir: artifactDir,
		BundleName:  "workspace-archive-bundle",
		AgentName:   "workspace-archive-pi",
		OutputName:  "deploy.json",
	})
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})

	send, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "workspace-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "workspace archive boundaries",
		"write workspace archive file",
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(send, "data", "session", "id")
	messageID := stringAt(send, "data", "message", "id")
	if _, err := env.waitForMessageStatus(ctx, messageID, "completed", filepath.Join(artifactDir, "workspace-message.json"), 180*time.Second); err != nil {
		return err
	}

	rootArchive, err := env.apiGetBytes(ctx, sessionWorkspaceArchivePath(sessionID, ""))
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(artifactDir, "workspace-root.zip"), rootArchive, 0o644); err != nil {
		return err
	}
	if _, err := readZipFile(rootArchive, "reports/e2e-workspace.txt"); err != nil {
		return err
	}
	if unsafe := unsafeZipEntryName(rootArchive); unsafe != "" {
		return fmt.Errorf("root workspace archive contained unsafe zip entry %q", unsafe)
	}

	reportsArchive, err := env.apiGetBytes(ctx, sessionWorkspaceArchivePath(sessionID, "reports"))
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(artifactDir, "workspace-reports.zip"), reportsArchive, 0o644); err != nil {
		return err
	}
	reportFile, err := readZipFile(reportsArchive, "reports/e2e-workspace.txt")
	if err != nil {
		return err
	}
	if !bytes.Contains(reportFile, []byte("workspace archive e2e content")) {
		return fmt.Errorf("reports archive had wrong file content: %s", string(reportFile))
	}

	for _, check := range []struct {
		name string
		path string
	}{
		{name: "missing-path", path: sessionWorkspaceArchivePath(sessionID, "missing")},
		{name: "file-path", path: sessionWorkspaceArchivePath(sessionID, "reports/e2e-workspace.txt")},
		{name: "path-traversal", path: sessionWorkspaceArchivePath(sessionID, "../etc")},
	} {
		response, err := env.apiRequestBytes(ctx, apiBytesRequest{
			Method:     http.MethodGet,
			Path:       check.path,
			Authorize:  true,
			OutputFile: filepath.Join(artifactDir, check.name+".json"),
		})
		if err != nil {
			return err
		}
		if response.Status != http.StatusBadRequest || !jsonHasDetail(response.JSON) {
			return fmt.Errorf("%s returned unexpected response: %d %s", check.name, response.Status, string(response.Body))
		}
	}
	return nil
}
