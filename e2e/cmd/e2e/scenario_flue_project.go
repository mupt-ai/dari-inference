package main

import (
	"context"
	"fmt"
	"path/filepath"
	"strings"
	"time"
)

func testFlueProject(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("14_flue_project")
	deploy, err := env.deployBundle(
		ctx,
		filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "flue-project"),
		"flue-project",
		filepath.Join(artifactDir, "deploy.json"),
	)
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	versionID := firstString(deploy, []string{"data", "version_id"}, []string{"data", "active_version_id"})

	versionFiles, err := env.runDariJSON(
		ctx,
		filepath.Join(artifactDir, "version-files.json"),
		"agent", "version", "files", agentID, versionID,
	)
	if err != nil {
		return err
	}
	for _, expectedFile := range []string{
		"package.json",
		"agents/chat.ts",
		"shared/config.ts",
		"shared/fake-provider.ts",
		"shared/stream.ts",
		"shared/text.ts",
		"shared/usage.ts",
	} {
		if !filesInclude(versionFiles, expectedFile) {
			return fmt.Errorf(
				"flue project version bundle did not include %s: %s",
				expectedFile,
				compactJSON(versionFiles),
			)
		}
	}
	if filesInclude(versionFiles, "flue_runtime_server.py") {
		return fmt.Errorf(
			"flue project fixture should not include a user-authored runtime server: %s",
			compactJSON(versionFiles),
		)
	}

	firstSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "first-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "flue project",
		"first regular flue turn",
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(firstSend, "data", "session", "id")
	firstMessageID := stringAt(firstSend, "data", "message", "id")
	firstMessage, err := env.waitForMessageStatus(
		ctx,
		firstMessageID,
		"completed",
		filepath.Join(artifactDir, "first-message.json"),
		240*time.Second,
	)
	if err != nil {
		return err
	}
	firstOutput := compactJSON(valueAt(firstMessage, "data", "output"))
	for _, expected := range []string{
		"multi-file-flue-e2e",
		"module=config",
		"turn=1",
		"said=first regular flue turn",
	} {
		if !strings.Contains(firstOutput, expected) {
			return fmt.Errorf("first flue project output missing %q: %s", expected, firstOutput)
		}
	}

	secondSend, err := env.runDariJSON(
		ctx,
		filepath.Join(artifactDir, "second-send.json"),
		"session", "send", sessionID, "second regular flue turn",
	)
	if err != nil {
		return err
	}
	secondMessageID := stringAt(secondSend, "data", "message", "id")
	secondMessage, err := env.waitForMessageStatus(
		ctx,
		secondMessageID,
		"completed",
		filepath.Join(artifactDir, "second-message.json"),
		180*time.Second,
	)
	if err != nil {
		return err
	}
	secondOutput := compactJSON(valueAt(secondMessage, "data", "output"))
	for _, expected := range []string{
		"multi-file-flue-e2e",
		"module=config",
		"turn=2",
		"said=second regular flue turn",
	} {
		if !strings.Contains(secondOutput, expected) {
			return fmt.Errorf("second flue project output missing %q: %s", expected, secondOutput)
		}
	}

	events, err := env.runDariJSON(
		ctx,
		filepath.Join(artifactDir, "events.json"),
		"session", "events", sessionID, "--limit", "100",
	)
	if err != nil {
		return err
	}
	if countEventsOfType(events, "assistant.message_completed") < 2 {
		return fmt.Errorf(
			"flue project session did not persist assistant events for both turns: %s",
			compactJSON(events),
		)
	}
	return nil
}
