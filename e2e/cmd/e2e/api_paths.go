package main

import (
	"net/url"
	"strings"
)

func apiPath(segments ...string) string {
	escaped := make([]string, 0, len(segments))
	for _, segment := range segments {
		escaped = append(escaped, url.PathEscape(segment))
	}
	return "/" + strings.Join(escaped, "/")
}

func pathWithQuery(path string, query url.Values) string {
	encoded := query.Encode()
	if encoded == "" {
		return path
	}
	return path + "?" + encoded
}

func agentsPath() string {
	return apiPath("v1", "agents")
}

func agentSessionsPath(agentID string) string {
	return apiPath("v1", "agents", agentID, "sessions")
}

func agentWebhookPath(agentID string) string {
	return apiPath("v1", "agents", agentID, "webhook")
}

func sessionPath(sessionID string) string {
	return apiPath("v1", "sessions", sessionID)
}

func sessionBatchesPath() string {
	return apiPath("v1", "session-batches")
}

func sessionEventsPath(sessionID string) string {
	return apiPath("v1", "sessions", sessionID, "events")
}

func sessionEventsPathWithLimit(sessionID string, limit string) string {
	return pathWithQuery(sessionEventsPath(sessionID), url.Values{"limit": []string{limit}})
}

func sessionMessagesPath(sessionID string) string {
	return apiPath("v1", "sessions", sessionID, "messages")
}

func sessionTranscriptPath(sessionID string) string {
	return apiPath("v1", "sessions", sessionID, "transcript")
}

func sessionWorkspaceArchivePath(sessionID string, workspacePath string) string {
	path := apiPath("v1", "sessions", sessionID, "workspace.zip")
	if workspacePath == "" {
		return path
	}
	return pathWithQuery(path, url.Values{"path": []string{workspacePath}})
}

func sessionStreamReplayPath(sessionID string) string {
	return pathWithQuery(
		apiPath("v1", "sessions", sessionID, "stream"),
		url.Values{"replay_once": []string{"true"}},
	)
}

func messagePath(messageID string) string {
	return apiPath("v1", "messages", messageID)
}

func filesPath() string {
	return apiPath("v1", "files")
}

func webhookControlPath(action string) string {
	return apiPath("_control", action)
}
