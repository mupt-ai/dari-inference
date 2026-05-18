package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
)

func (env *testEnv) webhookReceiverJSON(ctx context.Context, method string, path string, payload any, outputFile string) (map[string]any, error) {
	var body io.Reader
	if payload != nil {
		data, err := json.Marshal(payload)
		if err != nil {
			return nil, err
		}
		body = bytes.NewReader(data)
	}
	request, err := http.NewRequestWithContext(ctx, method, env.webhookURL+path, body)
	if err != nil {
		return nil, err
	}
	if payload != nil {
		request.Header.Set("Content-Type", "application/json")
	}
	responseBody, err := env.sendHTTPRequest(request)
	if err != nil {
		return nil, err
	}
	if err := os.WriteFile(outputFile, responseBody, 0o644); err != nil {
		return nil, err
	}
	return parseSuccessJSON(responseBody)
}

func (env *testEnv) configureWebhook(ctx context.Context, artifactDir string, agentID string) (string, error) {
	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodDelete,
		webhookControlPath("reset"),
		nil,
		filepath.Join(artifactDir, "receiver-reset.json"),
	); err != nil {
		return "", err
	}
	webhookURL := "http://webhook-receiver:8090/dari-webhook"
	webhookSet, err := env.runDariJSON(ctx, filepath.Join(artifactDir, "webhook-set.json"), "agent", "webhook", "set", agentID, webhookURL)
	if err != nil {
		return "", err
	}
	signingSecret := stringAt(webhookSet, "data", "signing_secret")
	if signingSecret == "" {
		return "", fmt.Errorf("webhook set did not return signing secret: %s", compactJSON(webhookSet))
	}
	if _, err := env.webhookReceiverJSON(
		ctx,
		http.MethodPost,
		webhookControlPath("signing-secret"),
		map[string]any{"signing_secret": signingSecret},
		filepath.Join(artifactDir, "receiver-secret-set.json"),
	); err != nil {
		return "", err
	}
	return signingSecret, nil
}

func webhookDeliveriesWithType(root map[string]any, eventType string) []map[string]any {
	matches := []map[string]any{}
	for _, delivery := range arrayAt(root, "deliveries") {
		if stringAt(delivery, "payload", "type") == eventType {
			matches = append(matches, asMap(delivery))
		}
	}
	return matches
}

func sameWebhookID(deliveries []map[string]any) bool {
	if len(deliveries) == 0 {
		return false
	}
	first := stringAt(deliveries[0], "headers", "webhook_id")
	if first == "" {
		return false
	}
	for _, delivery := range deliveries[1:] {
		if stringAt(delivery, "headers", "webhook_id") != first {
			return false
		}
	}
	return true
}
