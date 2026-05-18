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

func testWebhookRetryAndIdempotency(ctx context.Context, env *testEnv) error {
	if env.webhookURL == "" {
		return errors.New("E2E_WEBHOOK_RECEIVER_URL must be set")
	}
	artifactDir := env.artifactDir("10_webhook_retry_and_idempotency")
	deploy, err := env.deployFixtureWithName(ctx, fixtureDeployRequest{
		ArtifactDir: artifactDir,
		BundleName:  "webhook-retry-bundle",
		AgentName:   "webhook-retry-pi",
		OutputName:  "deploy.json",
	})
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	signingSecret, err := env.configureWebhook(ctx, artifactDir, agentID)
	if err != nil {
		return err
	}

	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodPost,
		webhookControlPath("fail-next-deliveries"),
		map[string]any{"count": 1},
		filepath.Join(artifactDir, "receiver-fail-next-one.json"),
	); err != nil {
		return err
	}
	retrySend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "retry-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "webhook retry success",
		"call external webhook",
	)
	if err != nil {
		return err
	}
	retrySessionID := stringAt(retrySend, "data", "session", "id")
	retryMessageID := stringAt(retrySend, "data", "message", "id")
	if _, err := env.waitForEventType(ctx, retrySessionID, "tool.result_submitted", filepath.Join(artifactDir, "retry-tool-result.json"), 180*time.Second); err != nil {
		return err
	}
	if _, err := env.waitForMessageStatus(ctx, retryMessageID, "completed", filepath.Join(artifactDir, "retry-message.json"), 180*time.Second); err != nil {
		return err
	}
	retryDeliveries, err := env.webhookReceiverJSON(
		ctx,
		http.MethodGet,
		webhookControlPath("deliveries"),
		nil,
		filepath.Join(artifactDir, "retry-deliveries.json"),
	)
	if err != nil {
		return err
	}
	retryToolDeliveries := webhookDeliveriesWithType(retryDeliveries, "tool.call_requested")
	if len(retryToolDeliveries) < 2 {
		return fmt.Errorf("webhook retry did not redeliver after first failure: %s", compactJSON(retryDeliveries))
	}
	if !sameWebhookID(retryToolDeliveries) {
		return fmt.Errorf("webhook retry did not reuse the same delivery id: %s", compactJSON(retryDeliveries))
	}
	if len(arrayAt(retryDeliveries, "submissions")) != 1 {
		return fmt.Errorf("webhook retry submitted result more than once: %s", compactJSON(retryDeliveries))
	}

	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodDelete,
		webhookControlPath("reset"),
		nil,
		filepath.Join(artifactDir, "receiver-reset-before-failure.json"),
	); err != nil {
		return err
	}
	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodPost,
		webhookControlPath("signing-secret"),
		map[string]any{"signing_secret": signingSecret},
		filepath.Join(artifactDir, "receiver-secret-restored.json"),
	); err != nil {
		return err
	}
	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodPost,
		webhookControlPath("fail-next-deliveries"),
		map[string]any{"count": 20},
		filepath.Join(artifactDir, "receiver-fail-next-twenty.json"),
	); err != nil {
		return err
	}
	failedSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "delivery-failure-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "webhook delivery failure",
		"call external webhook",
	)
	if err != nil {
		return err
	}
	failedSessionID := stringAt(failedSend, "data", "session", "id")
	failedMessageID := stringAt(failedSend, "data", "message", "id")
	failureEvents, err := env.waitForEventType(ctx, failedSessionID, "webhook.delivery_failed", filepath.Join(artifactDir, "delivery-failed-events.json"), 140*time.Second)
	if err != nil {
		return err
	}
	failedRequest := findEvent(failureEvents, "tool.call_requested")
	toolCallID := stringAt(failedRequest, "data", "tool_call_id")
	if toolCallID == "" {
		return fmt.Errorf("failed webhook flow did not include tool_call_id: %s", compactJSON(failureEvents))
	}
	failureDeliveries, err := env.webhookReceiverJSON(
		ctx,
		http.MethodGet,
		webhookControlPath("deliveries"),
		nil,
		filepath.Join(artifactDir, "failure-deliveries.json"),
	)
	if err != nil {
		return err
	}
	failureToolDeliveries := webhookDeliveriesWithType(failureDeliveries, "tool.call_requested")
	if len(failureToolDeliveries) < 2 || !sameWebhookID(failureToolDeliveries) || len(arrayAt(failureDeliveries, "submissions")) != 0 {
		return fmt.Errorf("webhook exhausted retry path did not preserve idempotent delivery shape: %s", compactJSON(failureDeliveries))
	}
	if _, err := env.apiPostJSON(ctx, sessionEventsPath(failedSessionID), map[string]any{
		"type":         "tool.result_submitted",
		"message_id":   failedMessageID,
		"tool_call_id": toolCallID,
		"is_error":     false,
		"result": map[string]any{
			"matches":      []any{"manual-after-webhook-failure"},
			"echoed_query": "webhook-e2e",
		},
	}, filepath.Join(artifactDir, "manual-after-failure-submit.json")); err != nil {
		return err
	}
	failedMessage, err := env.waitForMessageStatus(ctx, failedMessageID, "completed", filepath.Join(artifactDir, "manual-after-failure-message.json"), 180*time.Second)
	if err != nil {
		return err
	}
	if !strings.Contains(compactJSON(valueAt(failedMessage, "data", "output")), "manual-after-webhook-failure") {
		return fmt.Errorf("session did not resume after manual result for failed webhook delivery: %s", compactJSON(failedMessage))
	}
	return nil
}
