package httpcontracts

import "testing"

func TestNormalizeTranscriptFiltersPersistentOrgResources(t *testing.T) {
	items := []interaction{
		{
			Name: "create_agent",
			Body: map[string]any{
				"agent_id":   "agt_current",
				"version_id": "ver_current",
			},
		},
		{
			Name: "list_agents",
			Body: map[string]any{
				"agents": []any{
					map[string]any{"id": "agt_old"},
					map[string]any{"id": "agt_current"},
				},
			},
		},
		{
			Name: "list_agent_versions",
			Body: map[string]any{
				"versions": []any{
					map[string]any{"id": "ver_old"},
					map[string]any{"id": "ver_current"},
				},
			},
		},
	}

	normalized := normalizeTranscript(items)

	agentsBody := normalized[1].Body.(map[string]any)
	agents := agentsBody["agents"].([]any)
	if len(agents) != 1 {
		t.Fatalf("agents length = %d, want 1", len(agents))
	}
	if got := agents[0].(map[string]any)["id"]; got != "<agent_id>" {
		t.Fatalf("agent id = %v, want normalized current agent id", got)
	}

	versionsBody := normalized[2].Body.(map[string]any)
	versions := versionsBody["versions"].([]any)
	if len(versions) != 1 {
		t.Fatalf("versions length = %d, want 1", len(versions))
	}
	if got := versions[0].(map[string]any)["id"]; got != "<version_id>" {
		t.Fatalf("version id = %v, want normalized current version id", got)
	}
}

func TestNormalizeTranscriptStabilizesWorkerRacedSessionResponses(t *testing.T) {
	items := []interaction{
		{
			Name: "send_user_message_session_event",
			Body: map[string]any{
				"message": map[string]any{"id": "msg_current", "status": "completed"},
				"session": map[string]any{
					"id":                  "sess_current",
					"status":              "completed",
					"last_message_status": "completed",
				},
			},
		},
		{
			Name: "list_session_events",
			Body: map[string]any{
				"events": []any{
					map[string]any{"sequence_number": float64(1), "type": "user.message"},
					map[string]any{"sequence_number": float64(4), "type": "message.status_changed"},
				},
			},
		},
		{
			Name: "list_session_messages",
			Body: map[string]any{
				"messages": []any{
					map[string]any{
						"id":           "msg_current",
						"attempt":      float64(2),
						"completed_at": "2026-05-18T00:00:00Z",
						"output":       map[string]any{"text": "done"},
						"status":       "completed",
					},
				},
			},
		},
	}

	normalized := normalizeTranscript(items)

	sendBody := normalized[0].Body.(map[string]any)
	if got := sendBody["message"].(map[string]any)["status"]; got != "<message_status>" {
		t.Fatalf("send response message.status = %v, want placeholder", got)
	}
	session := sendBody["session"].(map[string]any)
	if got := session["status"]; got != "<session_status>" {
		t.Fatalf("send response session.status = %v, want placeholder", got)
	}
	if got := session["last_message_status"]; got != "<message_status>" {
		t.Fatalf("send response session.last_message_status = %v, want placeholder", got)
	}

	eventsBody := normalized[1].Body.(map[string]any)
	events := eventsBody["events"].([]any)
	if len(events) != 1 {
		t.Fatalf("events length = %d, want 1", len(events))
	}

	messagesBody := normalized[2].Body.(map[string]any)
	message := messagesBody["messages"].([]any)[0].(map[string]any)
	expected := map[string]any{
		"attempt":      "<message_attempt>",
		"completed_at": "<timestamp>",
		"output":       "<message_output_or_null>",
		"status":       "<message_status>",
	}
	for key, want := range expected {
		if got := message[key]; got != want {
			t.Fatalf("message %q = %v, want %v", key, got, want)
		}
	}
}
