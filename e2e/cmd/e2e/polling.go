package main

import (
	"context"
	"fmt"
	"time"
)

func (env *testEnv) waitForMessageStatus(ctx context.Context, messageID string, desiredStatus string, outputFile string, timeout time.Duration) (map[string]any, error) {
	deadline := time.Now().Add(timeout)
	var last map[string]any
	for time.Now().Before(deadline) {
		response, err := env.apiGetJSON(ctx, messagePath(messageID), outputFile)
		if err == nil {
			last = response
			status := stringAt(response, "data", "status")
			if status == desiredStatus {
				return response, nil
			}
			if status == "failed" && desiredStatus != "failed" {
				return nil, fmt.Errorf("message %s failed: %s", messageID, compactJSON(response))
			}
		}
		time.Sleep(2 * time.Second)
	}
	return nil, fmt.Errorf("timed out waiting for message %s to reach %s; last response: %s", messageID, desiredStatus, compactJSON(last))
}

func (env *testEnv) waitForEventType(ctx context.Context, sessionID string, eventType string, outputFile string, timeout time.Duration) (map[string]any, error) {
	deadline := time.Now().Add(timeout)
	var last map[string]any
	for time.Now().Before(deadline) {
		response, err := env.apiGetJSON(ctx, sessionEventsPathWithLimit(sessionID, "200"), outputFile)
		if err == nil {
			last = response
			if eventsInclude(response, eventType) {
				return response, nil
			}
		}
		time.Sleep(2 * time.Second)
	}
	return nil, fmt.Errorf("timed out waiting for event %s in session %s; last response: %s", eventType, sessionID, compactJSON(last))
}
