package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

func testClaudeAgentSDKCustomRuntime(ctx context.Context, env *testEnv) error {
	if os.Getenv("E2E_RUN_CLAUDE_AGENT_SDK_E2B") != "1" {
		fmt.Println("skipping claude-agent-sdk-custom-runtime; set E2E_RUN_CLAUDE_AGENT_SDK_E2B=1 to run external E2B/Anthropic test")
		return nil
	}
	if os.Getenv("E2B_API_KEY") == "" || os.Getenv("ANTHROPIC_API_KEY") == "" {
		return fmt.Errorf("E2B_API_KEY and ANTHROPIC_API_KEY must be set for claude-agent-sdk-custom-runtime")
	}

	artifactDir := env.artifactDir("14_claude_agent_sdk_custom_runtime")
	bundleDir := filepath.Join(env.tempDir, "bundles", "claude-agent-sdk-custom-runtime")
	if err := os.RemoveAll(bundleDir); err != nil {
		return err
	}
	if err := copyDirectory(filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "claude-agent-sdk-custom-runtime"), bundleDir); err != nil {
		return err
	}
	if err := replaceTextInFile(filepath.Join(bundleDir, "dari.yml"), "__ANTHROPIC_API_KEY__", os.Getenv("ANTHROPIC_API_KEY")); err != nil {
		return err
	}

	deploy, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "deploy.json"), "deploy", "--quiet", bundleDir)
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	versionID := firstString(deploy, []string{"data", "version_id"}, []string{"data", "active_version_id"})

	versionFiles, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "version-files.json"), "agent", "version", "files", agentID, versionID)
	if err != nil {
		return err
	}
	for _, path := range []string{"custom_runtime_server.py", "setup.sh", "prompts/system.md"} {
		if !filesInclude(versionFiles, path) {
			return fmt.Errorf("claude agent sdk version bundle did not include %s: %s", path, compactJSON(versionFiles))
		}
	}

	nonce := fmt.Sprintf("dari-memory-%d", time.Now().UnixNano())
	firstSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "first-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "claude agent sdk memory",
		fmt.Sprintf("Remember this nonce for the next turn: %s. Reply exactly STORED.", nonce),
	)
	if err != nil {
		return err
	}
	sessionID := stringAt(firstSend, "data", "session", "id")
	firstMessageID := stringAt(firstSend, "data", "message", "id")
	firstMessage, err := env.waitForMessageStatus(ctx, firstMessageID, "completed", filepath.Join(artifactDir, "first-message.json"), 300*time.Second)
	if err != nil {
		return err
	}
	if output := compactJSON(valueAt(firstMessage, "data", "output")); !strings.Contains(output, "STORED") {
		return fmt.Errorf("first Claude Agent SDK output did not confirm memory setup: %s", output)
	}

	secondSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "second-send.json"),
		"session", "send",
		sessionID,
		"What nonce did I ask you to remember? Reply with only the nonce.",
	)
	if err != nil {
		return err
	}
	secondMessageID := stringAt(secondSend, "data", "message", "id")
	secondMessage, err := env.waitForMessageStatus(ctx, secondMessageID, "completed", filepath.Join(artifactDir, "second-message.json"), 300*time.Second)
	if err != nil {
		return err
	}
	secondOutput := compactJSON(valueAt(secondMessage, "data", "output"))
	if !strings.Contains(secondOutput, nonce) {
		return fmt.Errorf("Claude Agent SDK did not resume conversation memory; want nonce %q in output: %s", nonce, secondOutput)
	}

	events, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "events.json"), "session", "events", sessionID, "--limit", "100")
	if err != nil {
		return err
	}
	if countEventsOfType(events, "assistant.message_completed") < 2 {
		return fmt.Errorf("Claude Agent SDK session did not persist both assistant events: %s", compactJSON(events))
	}
	return nil
}
