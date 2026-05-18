package main

import (
	"context"
	"fmt"
	"path/filepath"
	"strings"
	"time"
)

func testAPIIdempotencyAndMessageOrdering(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("06_api_idempotency_and_message_ordering")
	deploy, err := env.deployFixtureWithName(ctx, fixtureDeployRequest{
		ArtifactDir: artifactDir,
		BundleName:  "api-idempotency-bundle",
		AgentName:   "api-idempotency-pi",
		OutputName:  "deploy.json",
	})
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})

	session, err := env.apiPostJSON(ctx, agentSessionsPath(agentID), map[string]any{
		"name": "api idempotency",
	}, filepath.Join(artifactDir, "session-create.json"))
	if err != nil {
		return err
	}
	sessionID := stringAt(session, "data", "id")
	if sessionID == "" {
		return fmt.Errorf("session create response did not include id: %s", compactJSON(session))
	}

	firstPayload := map[string]any{
		"type": "user.message",
		"content": []any{
			map[string]any{"type": "text", "text": "idempotent api message one"},
		},
		"metadata": map[string]any{"case": "idempotency", "ordinal": 1},
	}
	first, err := env.apiPostJSONWithHeaders(ctx, apiPostJSONRequest{
		Path:    sessionEventsPath(sessionID),
		Payload: firstPayload,
		Headers: map[string]string{
			"Idempotency-Key": "api-idempotency-message-one",
		},
		OutputFile: filepath.Join(artifactDir, "first-send.json"),
	})
	if err != nil {
		return err
	}
	duplicate, err := env.apiPostJSONWithHeaders(ctx, apiPostJSONRequest{
		Path:    sessionEventsPath(sessionID),
		Payload: firstPayload,
		Headers: map[string]string{
			"Idempotency-Key": "api-idempotency-message-one",
		},
		OutputFile: filepath.Join(artifactDir, "duplicate-send.json"),
	})
	if err != nil {
		return err
	}
	firstEventID := stringAt(first, "data", "event", "id")
	firstMessageID := stringAt(first, "data", "message", "id")
	if firstEventID == "" || firstMessageID == "" {
		return fmt.Errorf("first idempotent send did not include event/message ids: %s", compactJSON(first))
	}
	if stringAt(duplicate, "data", "event", "id") != firstEventID || stringAt(duplicate, "data", "message", "id") != firstMessageID {
		return fmt.Errorf("duplicate idempotent send did not return original event/message: first=%s duplicate=%s", compactJSON(first), compactJSON(duplicate))
	}

	second, err := env.apiPostJSONWithHeaders(ctx, apiPostJSONRequest{
		Path: sessionEventsPath(sessionID),
		Payload: map[string]any{
			"type": "user.message",
			"content": []any{
				map[string]any{"type": "text", "text": "idempotent api message two"},
			},
			"metadata": map[string]any{"case": "idempotency", "ordinal": 2},
		},
		Headers: map[string]string{
			"Idempotency-Key": "api-idempotency-message-two",
		},
		OutputFile: filepath.Join(artifactDir, "second-send.json"),
	})
	if err != nil {
		return err
	}
	secondMessageID := stringAt(second, "data", "message", "id")
	if secondMessageID == "" || secondMessageID == firstMessageID {
		return fmt.Errorf("second idempotent send did not create a distinct message: %s", compactJSON(second))
	}
	if _, err := env.waitForMessageStatus(ctx, firstMessageID, "completed", filepath.Join(artifactDir, "first-message.json"), 180*time.Second); err != nil {
		return err
	}
	if _, err := env.waitForMessageStatus(ctx, secondMessageID, "completed", filepath.Join(artifactDir, "second-message.json"), 180*time.Second); err != nil {
		return err
	}

	events, err := env.apiGetJSON(ctx, sessionEventsPath(sessionID), filepath.Join(artifactDir, "events.json"))
	if err != nil {
		return err
	}
	if got := countEventsOfType(events, "user.message"); got != 2 {
		return fmt.Errorf("idempotent sends produced %d user.message events, want 2: %s", got, compactJSON(events))
	}

	messages, err := env.apiGetJSON(ctx, sessionMessagesPath(sessionID), filepath.Join(artifactDir, "messages.json"))
	if err != nil {
		return err
	}
	messageRows := arrayAt(messages, "data", "messages")
	if len(messageRows) != 2 {
		return fmt.Errorf("message list produced %d messages, want 2: %s", len(messageRows), compactJSON(messages))
	}
	if stringAt(messageRows[0], "id") != firstMessageID || stringAt(messageRows[1], "id") != secondMessageID {
		return fmt.Errorf("message list did not preserve send order: %s", compactJSON(messages))
	}

	transcript, err := env.apiGetJSON(ctx, sessionTranscriptPath(sessionID), filepath.Join(artifactDir, "transcript.json"))
	if err != nil {
		return err
	}
	transcriptText := compactJSON(transcript)
	if !strings.Contains(transcriptText, "idempotent api message one") || !strings.Contains(transcriptText, "idempotent api message two") {
		return fmt.Errorf("transcript did not include both ordered API messages: %s", transcriptText)
	}
	return nil
}
