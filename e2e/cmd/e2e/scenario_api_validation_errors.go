package main

import (
	"context"
	"fmt"
	"net/http"
	"path/filepath"
)

func testAPIValidationErrors(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("07_api_validation_errors")
	deploy, err := env.deployFixtureWithName(ctx, fixtureDeployRequest{
		ArtifactDir: artifactDir,
		BundleName:  "api-validation-bundle",
		AgentName:   "api-validation-pi",
		OutputName:  "deploy.json",
	})
	if err != nil {
		return err
	}
	agentID := firstString(deploy, []string{"data", "agent_id"}, []string{"data", "id"})

	missingAuth, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method:     http.MethodGet,
		Path:       agentsPath(),
		OutputFile: filepath.Join(artifactDir, "missing-auth.json"),
	})
	if err != nil {
		return err
	}
	if missingAuth.Status != http.StatusUnauthorized || !jsonHasDetail(missingAuth.JSON) {
		return fmt.Errorf("missing auth returned unexpected response: %d %s", missingAuth.Status, string(missingAuth.Body))
	}

	missingSession, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method:     http.MethodGet,
		Path:       sessionPath("sess_missing_e2e"),
		Authorize:  true,
		OutputFile: filepath.Join(artifactDir, "missing-session.json"),
	})
	if err != nil {
		return err
	}
	if missingSession.Status != http.StatusNotFound || !jsonHasDetail(missingSession.JSON) {
		return fmt.Errorf("missing session returned unexpected response: %d %s", missingSession.Status, string(missingSession.Body))
	}

	missingAgentWebhook, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method:     http.MethodGet,
		Path:       agentWebhookPath("agt_missing_e2e"),
		Authorize:  true,
		OutputFile: filepath.Join(artifactDir, "missing-agent-webhook.json"),
	})
	if err != nil {
		return err
	}
	if missingAgentWebhook.Status != http.StatusNotFound || !jsonHasDetail(missingAgentWebhook.JSON) {
		return fmt.Errorf("missing agent webhook returned unexpected response: %d %s", missingAgentWebhook.Status, string(missingAgentWebhook.Body))
	}

	session, err := env.apiPostJSON(ctx, agentSessionsPath(agentID), map[string]any{
		"name": "validation errors",
	}, filepath.Join(artifactDir, "session-create.json"))
	if err != nil {
		return err
	}
	sessionID := stringAt(session, "data", "id")

	invalidEventType, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method: http.MethodPost,
		Path:   sessionEventsPath(sessionID),
		Payload: map[string]any{
			"type":    "not.a.valid.event",
			"content": []any{map[string]any{"type": "text", "text": "invalid"}},
		},
		Authorize:  true,
		OutputFile: filepath.Join(artifactDir, "invalid-event-type.json"),
	})
	if err != nil {
		return err
	}
	if !statusIn(invalidEventType.Status, http.StatusBadRequest, http.StatusUnprocessableEntity) || !jsonHasDetail(invalidEventType.JSON) {
		return fmt.Errorf("invalid event type returned unexpected response: %d %s", invalidEventType.Status, string(invalidEventType.Body))
	}

	invalidFileRef, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method: http.MethodPost,
		Path:   sessionEventsPath(sessionID),
		Payload: map[string]any{
			"type": "user.message",
			"content": []any{
				map[string]any{"type": "text", "text": "bad file reference"},
				map[string]any{"type": "file", "file_id": "file_missing_e2e"},
			},
		},
		Authorize:  true,
		OutputFile: filepath.Join(artifactDir, "invalid-file-reference.json"),
	})
	if err != nil {
		return err
	}
	if !statusIn(invalidFileRef.Status, http.StatusBadRequest, http.StatusNotFound, http.StatusUnprocessableEntity) || !jsonHasDetail(invalidFileRef.JSON) {
		return fmt.Errorf("invalid file reference returned unexpected response: %d %s", invalidFileRef.Status, string(invalidFileRef.Body))
	}

	invalidWebhookURL, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method: http.MethodPut,
		Path:   agentWebhookPath(agentID),
		Payload: map[string]any{
			"webhook_url": "https://user:pass@example.com/dari",
		},
		Authorize:  true,
		OutputFile: filepath.Join(artifactDir, "invalid-webhook-url.json"),
	})
	if err != nil {
		return err
	}
	if !statusIn(invalidWebhookURL.Status, http.StatusBadRequest, http.StatusUnprocessableEntity) || !jsonHasDetail(invalidWebhookURL.JSON) {
		return fmt.Errorf("invalid webhook URL returned unexpected response: %d %s", invalidWebhookURL.Status, string(invalidWebhookURL.Body))
	}
	return nil
}
