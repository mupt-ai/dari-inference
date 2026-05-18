package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func testCLISessionReferencesAndStdin(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("05_cli_session_references_and_stdin")
	agentName := "cli-session-reference-pi"
	deploy, err := env.deployFixtureWithName(ctx, fixtureDeployRequest{
		ArtifactDir: artifactDir,
		BundleName:  "cli-session-reference-bundle",
		AgentName:   agentName,
		OutputName:  "deploy.json",
	})
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	if agentID == "" {
		return fmt.Errorf("deploy response did not include agent id: %s", compactJSON(deploy))
	}

	sessionName := "stdin reference session"
	sessionCreate, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-create.json"),
		"session", "create",
		"--agent", agentName,
		"--name", sessionName,
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(sessionCreate, "data", "id")
	if sessionID == "" || stringAt(sessionCreate, "data", "agent_id") != agentID {
		return fmt.Errorf("session create by agent name returned wrong session: %s", compactJSON(sessionCreate))
	}

	stdinText := "message sent through stdin reference path"
	sendOutput, err := env.runDariWithInput(ctx, []byte(stdinText+"\n"),
		"session", "send",
		"--agent", agentName,
		"--stdin",
		sessionName,
	)
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(artifactDir, "stdin-send.json"), sendOutput, 0o644); err != nil {
		return err
	}
	sendResponse, err := parseSuccessJSON(sendOutput)
	if err != nil {
		return err
	}
	messageID := stringAt(sendResponse, "data", "message", "id")
	if messageID == "" {
		return fmt.Errorf("stdin send response did not include message id: %s", compactJSON(sendResponse))
	}
	message, err := env.waitForMessageStatus(ctx, messageID, "completed", filepath.Join(artifactDir, "stdin-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if !strings.Contains(compactJSON(valueAt(message, "data", "output")), stdinText) {
		return fmt.Errorf("stdin message output did not include submitted text: %s", compactJSON(message))
	}

	sessionGet, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-get-by-name.json"),
		"session", "get",
		"--agent", agentName,
		sessionName,
	)
	if err != nil {
		return err
	}
	if stringAt(sessionGet, "data", "id") != sessionID {
		return fmt.Errorf("session get by name returned wrong session: %s", compactJSON(sessionGet))
	}

	sessionEvents, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-events-by-name.json"),
		"session", "events",
		"--agent", agentName,
		sessionName,
		"--limit", "5",
	)
	if err != nil {
		return err
	}
	if !eventsInclude(sessionEvents, "user.message") || !eventsInclude(sessionEvents, "assistant.message_completed") {
		return fmt.Errorf("session events by name did not include expected events: %s", compactJSON(sessionEvents))
	}

	sessionList, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-list-by-agent-name.json"),
		"session", "list",
		"--agent", agentName,
	)
	if err != nil {
		return err
	}
	if !arrayHasObjectWithFields(valueAt(sessionList, "data", "sessions"), map[string]any{"id": sessionID, "name": sessionName}) {
		return fmt.Errorf("session list by agent name did not include named session: %s", compactJSON(sessionList))
	}
	return nil
}
