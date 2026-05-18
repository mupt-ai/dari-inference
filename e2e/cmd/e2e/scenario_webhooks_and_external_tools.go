package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"path/filepath"
	"strings"
	"time"
)

func testWebhooksAndExternalTools(ctx context.Context, env *testEnv) error {
	if env.webhookURL == "" {
		return errors.New("E2E_WEBHOOK_RECEIVER_URL must be set")
	}
	artifactDir := env.artifactDir("03_webhooks_and_external_tools")
	deploy, err := env.deployBundle(ctx, filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "public-workflow-pi"), "public-workflow-pi-webhooks", filepath.Join(artifactDir, "deploy.json"))
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})

	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodDelete,
		webhookControlPath("reset"),
		nil,
		filepath.Join(artifactDir, "receiver-reset.json"),
	); err != nil {
		return err
	}

	webhookGetEmpty, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-get-empty.json"), "agent", "webhook", "get", agentID)
	if err != nil {
		return err
	}
	if valueAt(webhookGetEmpty, "data", "webhook_url") != nil || boolAt(webhookGetEmpty, "data", "signing_enabled") {
		return fmt.Errorf("initial webhook config was not empty: %s", compactJSON(webhookGetEmpty))
	}

	webhookURL := "http://webhook-receiver:8090/dari-webhook"
	webhookSet, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-set.json"), "agent", "webhook", "set", agentID, webhookURL)
	if err != nil {
		return err
	}
	signingSecret := stringAt(webhookSet, "data", "signing_secret")
	if stringAt(webhookSet, "data", "webhook_url") != webhookURL || !boolAt(webhookSet, "data", "signing_enabled") || signingSecret == "" {
		return fmt.Errorf("webhook set did not return the one-time signing secret: %s", compactJSON(webhookSet))
	}
	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodPost,
		webhookControlPath("signing-secret"),
		map[string]any{"signing_secret": signingSecret},
		filepath.Join(artifactDir, "receiver-secret-set.json"),
	); err != nil {
		return err
	}

	webhookGetConfigured, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-get-configured.json"), "agent", "webhook", "get", agentID)
	if err != nil {
		return err
	}
	if stringAt(webhookGetConfigured, "data", "webhook_url") != webhookURL ||
		!boolAt(webhookGetConfigured, "data", "signing_enabled") ||
		valueAt(webhookGetConfigured, "data", "signing_secret") != nil {
		return fmt.Errorf("webhook get leaked or omitted config fields: %s", compactJSON(webhookGetConfigured))
	}

	webhookRotate, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-rotate.json"), "agent", "webhook", "rotate-secret", agentID)
	if err != nil {
		return err
	}
	rotatedSecret := stringAt(webhookRotate, "data", "signing_secret")
	if stringAt(webhookRotate, "data", "webhook_url") != webhookURL || !boolAt(webhookRotate, "data", "signing_enabled") || rotatedSecret == "" || rotatedSecret == signingSecret {
		return fmt.Errorf("webhook rotate did not return a new signing secret: %s", compactJSON(webhookRotate))
	}
	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodPost,
		webhookControlPath("signing-secret"),
		map[string]any{"signing_secret": rotatedSecret},
		filepath.Join(artifactDir, "receiver-secret-rotated.json"),
	); err != nil {
		return err
	}

	webhookSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "webhook external tool",
		"call external webhook",
	)
	if err != nil {
		return err
	}
	webhookSessionID := stringAt(webhookSend, "data", "session", "id")
	webhookMessageID := stringAt(webhookSend, "data", "message", "id")
	if _, err := env.waitForEventType(ctx, webhookSessionID, "tool.call_requested", filepath.Join(artifactDir, "webhook-events-tool-request.json"), 180*time.Second); err != nil {
		return err
	}
	if _, err := env.waitForEventType(ctx, webhookSessionID, "tool.result_submitted", filepath.Join(artifactDir, "webhook-events-tool-result.json"), 180*time.Second); err != nil {
		return err
	}
	webhookMessage, err := env.waitForMessageStatus(ctx, webhookMessageID, "completed", filepath.Join(artifactDir, "webhook-message.json"), 180*time.Second)
	if err != nil {
		return err
	}

	deliveries, err := env.webhookReceiverJSON(
		ctx,
		http.MethodGet,
		webhookControlPath("deliveries"),
		nil,
		filepath.Join(artifactDir, "receiver-deliveries.json"),
	)
	if err != nil {
		return err
	}
	toolDeliveries := webhookDeliveriesWithType(deliveries, "tool.call_requested")
	if len(toolDeliveries) != 1 {
		return fmt.Errorf("webhook receiver did not record one external tool delivery: %s", compactJSON(deliveries))
	}
	toolDelivery := toolDeliveries[0]
	if !boolAt(toolDelivery, "verified") || !boolAt(toolDelivery, "shape_ok") {
		return fmt.Errorf("webhook receiver did not verify signature and payload shape: %s", compactJSON(deliveries))
	}
	if stringAt(toolDelivery, "headers", "user_agent") != "Dari-Webhook/1.0" ||
		!strings.HasPrefix(stringAt(toolDelivery, "headers", "signature"), "v1=") {
		return fmt.Errorf("webhook delivery did not include documented headers: %s", compactJSON(deliveries))
	}
	payload := mapAt(toolDelivery, "payload")
	submitURL := stringAt(payload, "submit_url")
	if !strings.Contains(submitURL, sessionEventsPath(stringAt(payload, "session_id"))) {
		return fmt.Errorf("webhook payload did not include documented submit_url: %s", compactJSON(deliveries))
	}
	if stringAt(payload, "arguments", "query") != "webhook-e2e" || !boolAt(mapAt(deliveries, "submissions", "0"), "ok") {
		return fmt.Errorf("webhook receiver did not submit the external tool result: %s", compactJSON(deliveries))
	}
	if !strings.Contains(compactJSON(valueAt(webhookMessage, "data", "output")), "webhook-result-e2e") {
		return fmt.Errorf("session did not resume with the webhook-submitted tool result: %s", compactJSON(webhookMessage))
	}

	webhookClear, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-clear.json"), "agent", "webhook", "clear", agentID)
	if err != nil {
		return err
	}
	if valueAt(webhookClear, "data", "webhook_url") != nil || boolAt(webhookClear, "data", "signing_enabled") {
		return fmt.Errorf("webhook clear did not remove the config: %s", compactJSON(webhookClear))
	}

	manualSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "manual-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "manual external tool",
		"call external manual",
	)
	if err != nil {
		return err
	}
	manualSessionID := stringAt(manualSend, "data", "session", "id")
	manualMessageID := stringAt(manualSend, "data", "message", "id")
	manualEvents, err := env.waitForEventType(ctx, manualSessionID, "tool.call_requested", filepath.Join(artifactDir, "manual-events-tool-request.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if _, err := env.waitForMessageStatus(ctx, manualMessageID, "waiting_for_tool", filepath.Join(artifactDir, "manual-waiting-message.json"), 180*time.Second); err != nil {
		return err
	}
	toolCallID := stringAt(findEvent(manualEvents, "tool.call_requested"), "data", "tool_call_id")
	if toolCallID == "" {
		return fmt.Errorf("manual external tool request did not include tool_call_id: %s", compactJSON(manualEvents))
	}
	if _, err := env.apiPostJSON(ctx, sessionEventsPath(manualSessionID), map[string]any{
		"type":         "tool.result_submitted",
		"message_id":   manualMessageID,
		"tool_call_id": toolCallID,
		"is_error":     false,
		"result": map[string]any{
			"matches":      []any{"manual-submit"},
			"echoed_query": "manual-e2e",
		},
	}, filepath.Join(artifactDir, "manual-submit.json")); err != nil {
		return err
	}
	if _, err := env.waitForEventType(ctx, manualSessionID, "tool.result_submitted", filepath.Join(artifactDir, "manual-events-tool-result.json"), 180*time.Second); err != nil {
		return err
	}
	manualMessage, err := env.waitForMessageStatus(ctx, manualMessageID, "completed", filepath.Join(artifactDir, "manual-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if !strings.Contains(compactJSON(valueAt(manualMessage, "data", "output")), "manual-submit") {
		return fmt.Errorf("manual external tool result did not resume the session: %s", compactJSON(manualMessage))
	}

	deliveriesAfterManual, err := env.webhookReceiverJSON(
		ctx,
		http.MethodGet,
		webhookControlPath("deliveries"),
		nil,
		filepath.Join(artifactDir, "receiver-after-manual.json"),
	)
	if err != nil {
		return err
	}
	if len(webhookDeliveriesWithType(deliveriesAfterManual, "tool.call_requested")) != 1 {
		return fmt.Errorf("manual external tool flow delivered a webhook after the config was cleared: %s", compactJSON(deliveriesAfterManual))
	}
	return nil
}
