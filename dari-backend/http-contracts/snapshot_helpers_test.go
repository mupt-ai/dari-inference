package httpcontracts

import (
	"regexp"
	"strings"
	"time"
)

type interaction struct {
	Name   string `json:"name"`
	Method string `json:"method"`
	Path   string `json:"path"`
	Status int    `json:"status"`
	Body   any    `json:"body"`
}

func normalizeTranscript(items []interaction) []interaction {
	agentID, versionID := createdAgentIdentifiers(items)

	out := make([]interaction, 0, len(items))
	for _, item := range items {
		body := normalizeInteractionBody(item, agentID, versionID)
		out = append(out, interaction{
			Name:   item.Name,
			Method: item.Method,
			Path:   normalizeString(item.Path),
			Status: item.Status,
			Body:   normalizeValue(body, ""),
		})
	}
	return out
}

func createdAgentIdentifiers(items []interaction) (string, string) {
	for _, item := range items {
		if item.Name != "create_agent" {
			continue
		}
		body, ok := item.Body.(map[string]any)
		if !ok {
			return "", ""
		}
		agentID, _ := body["agent_id"].(string)
		if agentID == "" {
			agentID, _ = body["id"].(string)
		}
		versionID, _ := body["version_id"].(string)
		return agentID, versionID
	}
	return "", ""
}

func normalizeInteractionBody(item interaction, agentID string, versionID string) any {
	switch item.Name {
	case "list_agents":
		return filterListAgentsBody(item.Body, agentID)
	case "list_agent_versions":
		return filterAgentVersionsBody(item.Body, versionID)
	case "send_user_message_session_event":
		return stableSendSessionEventBody(item.Body)
	case "list_session_events":
		return stableSessionEventsBody(item.Body)
	case "list_session_messages":
		return stableSessionMessagesBody(item.Body)
	default:
		return item.Body
	}
}

func filterListAgentsBody(value any, agentID string) any {
	if agentID == "" {
		return value
	}
	body, ok := cloneValue(value).(map[string]any)
	if !ok {
		return value
	}
	agents, ok := body["agents"].([]any)
	if !ok {
		return body
	}
	filtered := make([]any, 0, len(agents))
	for _, item := range agents {
		agent, ok := item.(map[string]any)
		if !ok {
			continue
		}
		if id, _ := agent["id"].(string); id == agentID {
			filtered = append(filtered, agent)
		}
	}
	body["agents"] = filtered
	return body
}

func filterAgentVersionsBody(value any, versionID string) any {
	if versionID == "" {
		return value
	}
	body, ok := cloneValue(value).(map[string]any)
	if !ok {
		return value
	}
	versions, ok := body["versions"].([]any)
	if !ok {
		return body
	}
	filtered := make([]any, 0, len(versions))
	for _, item := range versions {
		version, ok := item.(map[string]any)
		if !ok {
			continue
		}
		if id, _ := version["id"].(string); id == versionID {
			filtered = append(filtered, version)
		}
	}
	body["versions"] = filtered
	return body
}

func stableSendSessionEventBody(value any) any {
	body, ok := cloneValue(value).(map[string]any)
	if !ok {
		return value
	}
	if message, ok := body["message"].(map[string]any); ok {
		normalizeExistingField(message, "status", "<message_status>")
	}
	if session, ok := body["session"].(map[string]any); ok {
		normalizeExistingField(session, "status", "<session_status>")
		normalizeExistingField(session, "last_message_status", "<message_status>")
	}
	return body
}

func stableSessionEventsBody(value any) any {
	body, ok := cloneValue(value).(map[string]any)
	if !ok {
		return value
	}
	events, ok := body["events"].([]any)
	if !ok {
		return body
	}
	stable := make([]any, 0, len(events))
	for _, item := range events {
		event, ok := item.(map[string]any)
		if !ok {
			continue
		}
		sequence, ok := numericValue(event["sequence_number"])
		if ok && sequence > 3 {
			continue
		}
		stable = append(stable, event)
	}
	body["events"] = stable
	return body
}

func stableSessionMessagesBody(value any) any {
	body, ok := cloneValue(value).(map[string]any)
	if !ok {
		return value
	}
	messages, ok := body["messages"].([]any)
	if !ok {
		return body
	}
	for _, item := range messages {
		message, ok := item.(map[string]any)
		if !ok {
			continue
		}
		normalizeExistingField(message, "attempt", "<message_attempt>")
		normalizeExistingField(message, "completed_at", "<timestamp>")
		normalizeExistingField(message, "output", "<message_output_or_null>")
		normalizeExistingField(message, "status", "<message_status>")
	}
	return body
}

func normalizeExistingField(obj map[string]any, key string, replacement any) {
	if _, ok := obj[key]; ok {
		obj[key] = replacement
	}
}

func cloneValue(value any) any {
	switch typed := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(typed))
		for key, item := range typed {
			out[key] = cloneValue(item)
		}
		return out
	case []any:
		out := make([]any, len(typed))
		for idx, item := range typed {
			out[idx] = cloneValue(item)
		}
		return out
	default:
		return value
	}
}

func numericValue(value any) (float64, bool) {
	switch typed := value.(type) {
	case float64:
		return typed, true
	case float32:
		return float64(typed), true
	case int:
		return float64(typed), true
	case int64:
		return float64(typed), true
	case int32:
		return float64(typed), true
	default:
		return 0, false
	}
}

func normalizeValue(value any, key string) any {
	switch typed := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(typed))
		for itemKey, itemValue := range typed {
			out[itemKey] = normalizeValue(itemValue, itemKey)
		}
		return out
	case []any:
		out := make([]any, 0, len(typed))
		for _, item := range typed {
			out = append(out, normalizeValue(item, ""))
		}
		return out
	case string:
		switch key {
		case "upload_url":
			return "<upload_url>"
		case "agent_url":
			return "<agent_url>"
		case "request_id", "requestId", "x_request_id", "x-request-id":
			return "<request_id>"
		}
		if strings.HasSuffix(key, "_at") || key == "expires_at" || isTimestamp(typed) {
			return "<timestamp>"
		}
		return normalizeString(typed)
	default:
		return value
	}
}

func normalizeString(value string) string {
	if isUploadURL(value) {
		return "<upload_url>"
	}
	if isAgentURL(value) {
		return "<agent_url>"
	}
	if isTimestamp(value) {
		return "<timestamp>"
	}
	normalized := value
	for _, replacement := range stringReplacements {
		normalized = replacement.pattern.ReplaceAllString(normalized, replacement.value)
	}
	return normalized
}

func isTimestamp(value string) bool {
	if !strings.Contains(value, "T") {
		return false
	}
	_, err := time.Parse(time.RFC3339Nano, value)
	return err == nil
}

func isUploadURL(value string) bool {
	if !(strings.HasPrefix(value, "http://") || strings.HasPrefix(value, "https://")) {
		return false
	}
	return strings.Contains(value, "/_dev/object-upload/") ||
		strings.Contains(value, "X-Goog-Signature") ||
		strings.Contains(value, "storage.googleapis.com")
}

func isAgentURL(value string) bool {
	if !(strings.HasPrefix(value, "http://") || strings.HasPrefix(value, "https://")) {
		return false
	}
	return regexp.MustCompile(`/v1/agents/agt_[A-Za-z0-9_-]+$`).MatchString(value)
}

type regexReplacement struct {
	pattern *regexp.Regexp
	value   string
}

var stringReplacements = []regexReplacement{
	{pattern: regexp.MustCompile(`\bsrc_[A-Za-z0-9_-]+\b`), value: "<source_snapshot_id>"},
	{pattern: regexp.MustCompile(`\bagt_[A-Za-z0-9_-]+\b`), value: "<agent_id>"},
	{pattern: regexp.MustCompile(`\bver_[A-Za-z0-9_-]+\b`), value: "<version_id>"},
	{pattern: regexp.MustCompile(`\bsess_[A-Za-z0-9_-]+\b`), value: "<session_id>"},
	{pattern: regexp.MustCompile(`\bmsg_[A-Za-z0-9_-]+\b`), value: "<message_id>"},
	{pattern: regexp.MustCompile(`\bssec_[A-Za-z0-9_-]+\b`), value: "<session_event_id>"},
	{pattern: regexp.MustCompile(`\borg(?:_test)?_[A-Za-z0-9_-]+\b`), value: "<organization_id>"},
	{pattern: regexp.MustCompile(`\busr_[A-Za-z0-9_-]+\b`), value: "<user_id>"},
	{pattern: regexp.MustCompile(`\boak(?:_test)?_[A-Za-z0-9_-]+\b`), value: "<api_key_id>"},
}
