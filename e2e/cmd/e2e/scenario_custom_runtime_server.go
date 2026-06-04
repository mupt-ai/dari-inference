package main

import (
	"context"
	"fmt"
	"path/filepath"
	"strings"
	"time"
)

func testCustomRuntimeServer(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("13_custom_runtime_server")
	deploy, err := env.deployBundle(ctx, filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "custom-runtime-server-dummy"), "custom-runtime-server-dummy", filepath.Join(artifactDir, "deploy.json"))
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	versionID := firstString(deploy, []string{"data", "version_id"}, []string{"data", "active_version_id"})

	versionFiles, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "version-files.json"), "agent", "version", "files", agentID, versionID)
	if err != nil {
		return err
	}
	for _, path := range []string{
		"custom_runtime_server.py",
		"skills/runtime-server-fixture/SKILL.md",
	} {
		if !filesInclude(versionFiles, path) {
			return fmt.Errorf("custom runtime server version bundle did not include %s: %s", path, compactJSON(versionFiles))
		}
	}

	firstSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "first-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "custom runtime server",
		"first custom runtime server turn",
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(firstSend, "data", "session", "id")
	firstMessageID := stringAt(firstSend, "data", "message", "id")
	firstMessage, err := env.waitForMessageStatus(ctx, firstMessageID, "completed", filepath.Join(artifactDir, "first-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	firstOutput := compactJSON(valueAt(firstMessage, "data", "output"))
	for _, expected := range []string{
		"custom-runtime-server-e2e",
		"turn=1",
		"tool_count=1",
		"skill_count=1",
		"saw_read_tool=true",
		"saw_runtime_server_skill=true",
		"saw_state_ref=false",
		"manifest_port=8787",
		"listen_port=",
	} {
		if !strings.Contains(firstOutput, expected) {
			return fmt.Errorf("first custom runtime server output missing %q: %s", expected, firstOutput)
		}
	}

	firstEvents, err := env.waitForEventType(ctx, sessionID, "assistant.message_completed", filepath.Join(artifactDir, "first-events.json"), 180*time.Second)
	if err != nil {
		return err
	}
	firstEventText := compactJSON(valueAt(findEvent(firstEvents, "assistant.message_completed"), "data", "content"))
	if !strings.Contains(firstEventText, "turn=1") || !strings.Contains(firstEventText, "saw_state_ref=false") {
		return fmt.Errorf("first custom runtime server assistant event did not include server payload details: %s", compactJSON(firstEvents))
	}

	secondSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "second-send.json"), "session", "send", sessionID, "second custom runtime server turn")
	if err != nil {
		return err
	}
	secondMessageID := stringAt(secondSend, "data", "message", "id")
	secondMessage, err := env.waitForMessageStatus(ctx, secondMessageID, "completed", filepath.Join(artifactDir, "second-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	secondOutput := compactJSON(valueAt(secondMessage, "data", "output"))
	for _, expected := range []string{
		"turn=2",
		"saw_state_ref=true",
		"tool_count=1",
		"skill_count=1",
	} {
		if !strings.Contains(secondOutput, expected) {
			return fmt.Errorf("second custom runtime server output missing %q: %s", expected, secondOutput)
		}
	}

	secondEvents, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "second-events.json"), "session", "events", sessionID, "--limit", "100")
	if err != nil {
		return err
	}
	if countEventsOfType(secondEvents, "assistant.message_completed") < 2 {
		return fmt.Errorf("custom runtime server session did not persist assistant events for both turns: %s", compactJSON(secondEvents))
	}

	transcript, err := env.apiGetJSON(ctx, sessionTranscriptPath(sessionID), filepath.Join(artifactDir, "transcript.json"))
	if err != nil {
		return err
	}
	if !strings.Contains(compactJSON(transcript), "turn=2") {
		return fmt.Errorf("custom runtime server transcript did not include second assistant turn: %s", compactJSON(transcript))
	}
	return nil
}
