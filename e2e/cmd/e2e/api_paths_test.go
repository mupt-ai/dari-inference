package main

import "testing"

func TestAPIPathHelpersEscapeDynamicSegments(t *testing.T) {
	t.Parallel()

	if got := sessionEventsPath("sess/with slash"); got != "/v1/sessions/sess%2Fwith%20slash/events" {
		t.Fatalf("sessionEventsPath escaped path = %q", got)
	}
	if got := sessionWorkspaceArchivePath("sess_123", "../etc"); got != "/v1/sessions/sess_123/workspace.zip?path=..%2Fetc" {
		t.Fatalf("sessionWorkspaceArchivePath escaped query = %q", got)
	}
}
