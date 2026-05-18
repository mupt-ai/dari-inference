package main

import (
	"bytes"
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func testSessionRuntimeAndFiles(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("02_session_runtime_and_files")
	deploy, err := env.deployBundle(ctx, filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "public-workflow-pi"), "public-workflow-pi-session-runtime", filepath.Join(artifactDir, "deploy.json"))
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
		"tools/sandbox_echo/handler.py",
		"tools/external_lookup/tool.yml",
		"skills/session-fixture/SKILL.md",
		"extensions/tool-guard/index.js",
	} {
		if !filesInclude(versionFiles, path) {
			return fmt.Errorf("version bundle did not include %s: %s", path, compactJSON(versionFiles))
		}
	}

	sessionCreate, err := env.runDariJSONWithEnv(ctx,
		filepath.Join(artifactDir, "create-session.json"),
		[]string{
			"INTERNAL_API_TOKEN=sandbox-secret-e2e",
			"E2E_LLM_API_KEY=session-llm-override-e2e",
		},
		"session", "create",
		"--agent", agentID,
		"--name", "runtime options",
		"--secret-env", "INTERNAL_API_TOKEN",
		"--llm", "alt",
		"--llm-api-key-env", "E2E_LLM_API_KEY",
		"--internet-access",
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(sessionCreate, "data", "id")
	if stringAt(sessionCreate, "data", "agent_id") != agentID ||
		stringAt(sessionCreate, "data", "llm_id") != "alt" ||
		!boolAt(sessionCreate, "data", "internet_access") {
		return fmt.Errorf("session create did not persist runtime options: %s", compactJSON(sessionCreate))
	}

	sessionList, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-list.json"), "session", "list", "--agent", agentID)
	if err != nil {
		return err
	}
	if !arrayHasObjectWithFields(valueAt(sessionList, "data", "sessions"), map[string]any{"id": sessionID}) {
		return fmt.Errorf("session list did not include created session: %s", compactJSON(sessionList))
	}

	sessionGet, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-get.json"), "session", "get", sessionID)
	if err != nil {
		return err
	}
	if stringAt(sessionGet, "data", "id") != sessionID || stringAt(sessionGet, "data", "status") != "idle" {
		return fmt.Errorf("session get did not return the created idle session: %s", compactJSON(sessionGet))
	}

	runtimeSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "runtime-send.json"), "session", "send", sessionID, "check runtime env and llm override")
	if err != nil {
		return err
	}
	runtimeMessageID := stringAt(runtimeSend, "data", "message", "id")
	runtimeMessage, err := env.waitForMessageStatus(ctx, runtimeMessageID, "completed", filepath.Join(artifactDir, "runtime-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	runtimeText := compactJSON(valueAt(runtimeMessage, "data", "output"))
	if !strings.Contains(runtimeText, "INTERNAL_API_TOKEN=sandbox-secret-e2e") {
		return fmt.Errorf("runtime secret was not visible to the sandbox command: %s", compactJSON(runtimeMessage))
	}
	if strings.Contains(runtimeText, "LLM_OVERRIDE_PRESENT=present") {
		return fmt.Errorf("LLM API key override leaked into the sandbox environment: %s", compactJSON(runtimeMessage))
	}
	if !strings.Contains(runtimeText, "apiKey=session-llm-override-e2e") {
		return fmt.Errorf("LLM API key override was not used by the fake provider: %s", compactJSON(runtimeMessage))
	}

	autoSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "auto-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "auto-created no internet",
		"--no-internet-access",
		"auto create a session",
	)
	if err != nil {
		return err
	}
	if boolAt(autoSend, "data", "session", "internet_access") {
		return fmt.Errorf("auto-created session did not honor --no-internet-access: %s", compactJSON(autoSend))
	}
	autoMessageID := stringAt(autoSend, "data", "message", "id")
	if _, err := env.waitForMessageStatus(ctx, autoMessageID, "completed", filepath.Join(artifactDir, "auto-message.json"), 180*time.Second); err != nil {
		return err
	}

	sandboxEchoSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "sandbox-echo-send.json"), "session", "send", sessionID, "call sandbox echo custom tool")
	if err != nil {
		return err
	}
	sandboxEchoMessageID := stringAt(sandboxEchoSend, "data", "message", "id")
	sandboxEchoMessage, err := env.waitForMessageStatus(ctx, sandboxEchoMessageID, "completed", filepath.Join(artifactDir, "sandbox-echo-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if output := compactJSON(valueAt(sandboxEchoMessage, "data", "output")); !strings.Contains(output, "sandbox-echo-e2e") || !strings.Contains(output, "sandbox-executed") {
		return fmt.Errorf("sandbox custom tool did not run inside the session: %s", compactJSON(sandboxEchoMessage))
	}

	toolGuardSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "tool-guard-send.json"), "session", "send", sessionID, "check extension tool guard")
	if err != nil {
		return err
	}
	toolGuardMessageID := stringAt(toolGuardSend, "data", "message", "id")
	toolGuardMessage, err := env.waitForMessageStatus(ctx, toolGuardMessageID, "completed", filepath.Join(artifactDir, "tool-guard-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if output := compactJSON(valueAt(toolGuardMessage, "data", "output")); !strings.Contains(output, "tool-guard-blocked-e2e") {
		return fmt.Errorf("Pi extension did not block the guarded tool call: %s", compactJSON(toolGuardMessage))
	}

	uploadPath := filepath.Join(artifactDir, "upload.txt")
	if err := os.WriteFile(uploadPath, []byte("fixture-file-content-e2e\n"), 0o644); err != nil {
		return err
	}
	uploadFile, err := env.uploadFile(ctx, uploadPath, filepath.Join(artifactDir, "upload-file.json"))
	if err != nil {
		return err
	}
	fileID := stringAt(uploadFile, "data", "id")
	if stringAt(uploadFile, "data", "filename") != "upload.txt" || numberAt(uploadFile, "data", "size_bytes") <= 0 {
		return fmt.Errorf("file upload response did not include file metadata: %s", compactJSON(uploadFile))
	}

	fileSend, err := env.apiPostJSON(ctx, sessionEventsPath(sessionID), map[string]any{
		"type": "user.message",
		"content": []any{
			map[string]any{"type": "text", "text": "read uploaded file reference"},
			map[string]any{"type": "file", "file_id": fileID},
		},
	}, filepath.Join(artifactDir, "file-send.json"))
	if err != nil {
		return err
	}
	fileMessageID := stringAt(fileSend, "data", "message", "id")
	fileMessage, err := env.waitForMessageStatus(ctx, fileMessageID, "completed", filepath.Join(artifactDir, "file-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if !strings.Contains(compactJSON(valueAt(fileMessage, "data", "output")), "fixture-file-content-e2e") {
		return fmt.Errorf("message file reference was not materialized into the workspace: %s", compactJSON(fileMessage))
	}

	workspaceSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "workspace-send.json"), "session", "send", sessionID, "write workspace archive file")
	if err != nil {
		return err
	}
	workspaceMessageID := stringAt(workspaceSend, "data", "message", "id")
	if _, err := env.waitForMessageStatus(ctx, workspaceMessageID, "completed", filepath.Join(artifactDir, "workspace-message.json"), 180*time.Second); err != nil {
		return err
	}

	archiveBytes, err := env.apiGetBytes(ctx, sessionWorkspaceArchivePath(sessionID, "reports"))
	if err != nil {
		return err
	}
	archivePath := filepath.Join(artifactDir, "workspace.zip")
	if err := os.WriteFile(archivePath, archiveBytes, 0o644); err != nil {
		return err
	}
	workspaceFile, err := readZipFile(archiveBytes, "reports/e2e-workspace.txt")
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(artifactDir, "workspace-file.txt"), workspaceFile, 0o644); err != nil {
		return err
	}
	if !bytes.Contains(workspaceFile, []byte("workspace archive e2e content")) {
		return fmt.Errorf("workspace archive did not contain expected content: %s", string(workspaceFile))
	}

	sessionEvents, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "session-events.json"), "session", "events", sessionID, "--limit", "200")
	if err != nil {
		return err
	}
	if !eventsInclude(sessionEvents, "user.message") {
		return fmt.Errorf("session events did not include user.message: %s", compactJSON(sessionEvents))
	}
	if !eventsInclude(sessionEvents, "assistant.message_completed") {
		return fmt.Errorf("session events did not include assistant.message_completed: %s", compactJSON(sessionEvents))
	}

	streamBody, err := env.apiGetString(ctx, sessionStreamReplayPath(sessionID), "text/event-stream")
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(artifactDir, "session-stream.sse"), []byte(streamBody), 0o644); err != nil {
		return err
	}
	if !strings.Contains(streamBody, "event: user.message") || !strings.Contains(streamBody, "event: assistant.message_completed") {
		return fmt.Errorf("session SSE replay did not include expected events: %s", streamBody)
	}

	messages, err := env.apiGetJSON(ctx, sessionMessagesPath(sessionID), filepath.Join(artifactDir, "messages.json"))
	if err != nil {
		return err
	}
	if len(arrayAt(messages, "data", "messages")) < 3 {
		return fmt.Errorf("message list did not include expected messages: %s", compactJSON(messages))
	}

	messageGet, err := env.apiGetJSON(ctx, messagePath(workspaceMessageID), filepath.Join(artifactDir, "message-get.json"))
	if err != nil {
		return err
	}
	if stringAt(messageGet, "data", "id") != workspaceMessageID || stringAt(messageGet, "data", "status") != "completed" {
		return fmt.Errorf("get message did not return the completed message: %s", compactJSON(messageGet))
	}

	transcript, err := env.apiGetJSON(ctx, sessionTranscriptPath(sessionID), filepath.Join(artifactDir, "transcript.json"))
	if err != nil {
		return err
	}
	if stringAt(transcript, "data", "session", "id") != sessionID || len(arrayAt(transcript, "data", "timeline", "items")) == 0 {
		return fmt.Errorf("session transcript did not include timeline items: %s", compactJSON(transcript))
	}
	return nil
}
