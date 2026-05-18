package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"path/filepath"
	"time"
)

func testWebhookEventSubscriptions(ctx context.Context, env *testEnv) error {
	if env.webhookURL == "" {
		return errors.New("E2E_WEBHOOK_RECEIVER_URL must be set")
	}
	artifactDir := env.artifactDir("11_webhook_event_subscriptions")
	deploy, err := env.deployBundle(ctx, filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "public-workflow-pi"), "public-workflow-pi-webhook-events", filepath.Join(artifactDir, "deploy.json"))
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})
	if agentID == "" {
		return fmt.Errorf("deploy response did not include agent id: %s", compactJSON(deploy))
	}

	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodDelete,
		webhookControlPath("reset"),
		nil,
		filepath.Join(artifactDir, "receiver-reset.json"),
	); err != nil {
		return err
	}

	webhookURL := "http://webhook-receiver:8090/dari-webhook"
	eventTypes := []string{
		"tool.call_requested",
		"session.completed",
		"session.failed",
		"batch.completed",
		"batch.failed",
		"batch.partial_failed",
	}
	args := []string{"agent", "webhook", "set", agentID, webhookURL}
	for _, eventType := range eventTypes {
		args = append(args, "--event", eventType)
	}
	webhookSet, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-set-all-events.json"), args...)
	if err != nil {
		return err
	}
	signingSecret := stringAt(webhookSet, "data", "signing_secret")
	if signingSecret == "" || stringAt(webhookSet, "data", "webhook_url") != webhookURL || !boolAt(webhookSet, "data", "signing_enabled") {
		return fmt.Errorf("webhook set did not return configured signed webhook: %s", compactJSON(webhookSet))
	}
	for _, eventType := range eventTypes {
		if !arrayIncludesString(valueAt(webhookSet, "data", "event_types"), eventType) {
			return fmt.Errorf("webhook set response omitted event type %s: %s", eventType, compactJSON(webhookSet))
		}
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

	toolSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "tool-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "webhook event external tool",
		"call external webhook",
	)
	if err != nil {
		return err
	}
	toolSessionID := stringAt(toolSend, "data", "session", "id")
	toolMessageID := stringAt(toolSend, "data", "message", "id")
	if _, err := env.waitForEventType(ctx, toolSessionID, "tool.result_submitted", filepath.Join(artifactDir, "tool-result-events.json"), 180*time.Second); err != nil {
		return err
	}
	if _, err := env.waitForMessageStatus(ctx, toolMessageID, "completed", filepath.Join(artifactDir, "tool-message.json"), 180*time.Second); err != nil {
		return err
	}
	if _, _, err := env.waitForWebhookDelivery(ctx, "tool.call_requested", filepath.Join(artifactDir, "deliveries-tool-call-requested.json"), 180*time.Second, func(delivery map[string]any) bool {
		return boolAt(delivery, "verified") && stringAt(delivery, "payload", "session_id") == toolSessionID
	}); err != nil {
		return err
	}
	if _, _, err := env.waitForWebhookDelivery(ctx, "session.completed", filepath.Join(artifactDir, "deliveries-session-completed.json"), 180*time.Second, func(delivery map[string]any) bool {
		return boolAt(delivery, "verified") && stringAt(delivery, "payload", "data", "session_id") == toolSessionID
	}); err != nil {
		return err
	}

	failedSend, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "failed-send.json"),
		"session", "send",
		"--agent", agentID,
		"--name", "webhook event failed session",
		"force provider failure",
	)
	if err != nil {
		return err
	}
	failedSessionID := stringAt(failedSend, "data", "session", "id")
	failedMessageID := stringAt(failedSend, "data", "message", "id")
	if _, err := env.waitForMessageStatus(ctx, failedMessageID, "failed", filepath.Join(artifactDir, "failed-message.json"), 180*time.Second); err != nil {
		return err
	}
	if _, _, err := env.waitForWebhookDelivery(ctx, "session.failed", filepath.Join(artifactDir, "deliveries-session-failed.json"), 180*time.Second, func(delivery map[string]any) bool {
		return boolAt(delivery, "verified") && stringAt(delivery, "payload", "data", "session_id") == failedSessionID
	}); err != nil {
		return err
	}

	completedBatch, err := env.createLifecycleBatch(ctx, artifactDir, "completed", agentID, []string{"batch completed first", "batch completed second"})
	if err != nil {
		return err
	}
	if _, _, err := env.waitForWebhookDelivery(ctx, "batch.completed", filepath.Join(artifactDir, "deliveries-batch-completed.json"), 180*time.Second, batchDeliveryPredicate(completedBatch)); err != nil {
		return err
	}

	partialBatch, err := env.createLifecycleBatch(ctx, artifactDir, "partial", agentID, []string{"batch partial success", "force provider failure"})
	if err != nil {
		return err
	}
	if _, _, err := env.waitForWebhookDelivery(ctx, "batch.partial_failed", filepath.Join(artifactDir, "deliveries-batch-partial-failed.json"), 180*time.Second, batchDeliveryPredicate(partialBatch)); err != nil {
		return err
	}

	failedBatch, err := env.createLifecycleBatch(ctx, artifactDir, "failed", agentID, []string{"force provider failure", "force provider failure"})
	if err != nil {
		return err
	}
	if _, _, err := env.waitForWebhookDelivery(ctx, "batch.failed", filepath.Join(artifactDir, "deliveries-batch-failed.json"), 180*time.Second, batchDeliveryPredicate(failedBatch)); err != nil {
		return err
	}

	return nil
}

func (env *testEnv) createLifecycleBatch(ctx context.Context, artifactDir string, name string, agentID string, messages []string) (string, error) {
	items := make([]any, 0, len(messages))
	for index, message := range messages {
		items = append(items, map[string]any{
			"agent_id": agentID,
			"metadata": map[string]any{
				"managed_run_id": "webhook_event_subscriptions",
				"batch_case":     name,
				"task_index":     fmt.Sprintf("%d", index),
			},
			"message": map[string]any{
				"content": []any{map[string]any{"type": "text", "text": message}},
			},
		})
	}
	response, err := env.apiPostJSON(ctx, sessionBatchesPath(), map[string]any{
		"idempotency_key": "webhook-event-subscriptions-" + name,
		"items":           items,
	}, filepath.Join(artifactDir, "batch-"+name+".json"))
	if err != nil {
		return "", err
	}
	batchID := stringAt(response, "data", "batch_id")
	if batchID == "" {
		return "", fmt.Errorf("batch %s response did not include batch_id: %s", name, compactJSON(response))
	}
	return batchID, nil
}

func batchDeliveryPredicate(batchID string) func(map[string]any) bool {
	return func(delivery map[string]any) bool {
		return boolAt(delivery, "verified") && stringAt(delivery, "payload", "data", "batch_id") == batchID
	}
}
