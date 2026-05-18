package main

import (
	"context"
	"fmt"
	"path/filepath"
	"strings"
	"time"
)

func testExternalToolErrorResult(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("11_external_tool_error_result")
	deploy, err := env.deployFixtureWithName(ctx, fixtureDeployRequest{
		ArtifactDir: artifactDir,
		BundleName:  "external-error-bundle",
		AgentName:   "external-error-pi",
		OutputName:  "deploy.json",
	})
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	send, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "manual-error-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "external tool error result",
		"call external manual",
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(send, "data", "session", "id")
	messageID := stringAt(send, "data", "message", "id")
	events, err := env.waitForEventType(ctx, sessionID, "tool.call_requested", filepath.Join(artifactDir, "manual-error-tool-request.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if _, err := env.waitForMessageStatus(ctx, messageID, "waiting_for_tool", filepath.Join(artifactDir, "manual-error-waiting-message.json"), 180*time.Second); err != nil {
		return err
	}
	toolCallID := stringAt(findEvent(events, "tool.call_requested"), "data", "tool_call_id")
	if toolCallID == "" {
		return fmt.Errorf("manual error external tool request did not include tool_call_id: %s", compactJSON(events))
	}

	if _, err := env.apiPostJSON(ctx, sessionEventsPath(sessionID), map[string]any{
		"type":         "tool.result_submitted",
		"message_id":   messageID,
		"tool_call_id": toolCallID,
		"is_error":     true,
		"result": map[string]any{
			"error": "external-failure-e2e",
		},
	}, filepath.Join(artifactDir, "manual-error-submit.json")); err != nil {
		return err
	}
	if _, err := env.waitForEventType(ctx, sessionID, "tool.result_submitted", filepath.Join(artifactDir, "manual-error-tool-result.json"), 180*time.Second); err != nil {
		return err
	}
	message, err := env.waitForMessageStatus(ctx, messageID, "completed", filepath.Join(artifactDir, "manual-error-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if !strings.Contains(compactJSON(valueAt(message, "data", "output")), "external-failure-e2e") {
		return fmt.Errorf("external tool error result did not resume the session with error details: %s", compactJSON(message))
	}
	return nil
}
