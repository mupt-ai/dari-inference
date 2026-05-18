package main

import (
	"encoding/json"
	"fmt"
)

func parseJSON(data []byte) (map[string]any, error) {
	var value map[string]any
	if err := json.Unmarshal(data, &value); err != nil {
		return nil, fmt.Errorf("invalid JSON: %w\n%s", err, string(data))
	}
	return value, nil
}

func parseSuccessJSON(data []byte) (map[string]any, error) {
	value, err := parseJSON(data)
	if err != nil {
		return nil, err
	}
	return withDataEnvelope(value), nil
}

func withDataEnvelope(value map[string]any) map[string]any {
	if value == nil {
		return nil
	}
	if _, ok := value["data"]; ok {
		return value
	}

	wrapped := make(map[string]any, len(value)+1)
	for key, item := range value {
		wrapped[key] = item
	}
	wrapped["data"] = value
	return wrapped
}

func filesInclude(root map[string]any, path string) bool {
	for _, item := range arrayAt(root, "data", "files") {
		if stringAt(item, "path") == path {
			return true
		}
	}
	return false
}

func eventsInclude(root map[string]any, eventType string) bool {
	return findEvent(root, eventType) != nil
}

func findEvent(root map[string]any, eventType string) map[string]any {
	for _, event := range arrayAt(root, "data", "events") {
		if stringAt(event, "type") == eventType {
			return asMap(event)
		}
	}
	for _, event := range arrayAt(root, "events") {
		if stringAt(event, "type") == eventType {
			return asMap(event)
		}
	}
	return nil
}

func arrayHasObjectWithFields(value any, fields map[string]any) bool {
	for _, item := range asArray(value) {
		object := asMap(item)
		if object == nil {
			continue
		}
		matched := true
		for key, expected := range fields {
			if object[key] != expected {
				matched = false
				break
			}
		}
		if matched {
			return true
		}
	}
	return false
}

func arrayAt(value any, path ...string) []any {
	return asArray(valueAt(value, path...))
}

func mapAt(value any, path ...string) map[string]any {
	return asMap(valueAt(value, path...))
}

func stringAt(value any, path ...string) string {
	if stringValue, ok := valueAt(value, path...).(string); ok {
		return stringValue
	}
	return ""
}

func boolAt(value any, path ...string) bool {
	if boolValue, ok := valueAt(value, path...).(bool); ok {
		return boolValue
	}
	return false
}

func numberAt(value any, path ...string) float64 {
	if numberValue, ok := valueAt(value, path...).(float64); ok {
		return numberValue
	}
	return 0
}

func valueAt(value any, path ...string) any {
	current := value
	for _, part := range path {
		switch typed := current.(type) {
		case map[string]any:
			next, ok := typed[part]
			if !ok {
				return nil
			}
			current = next
		case []any:
			index := -1
			if _, err := fmt.Sscanf(part, "%d", &index); err != nil || index < 0 || index >= len(typed) {
				return nil
			}
			current = typed[index]
		default:
			return nil
		}
	}
	return current
}

func asMap(value any) map[string]any {
	if object, ok := value.(map[string]any); ok {
		return object
	}
	return nil
}

func asArray(value any) []any {
	if array, ok := value.([]any); ok {
		return array
	}
	return nil
}

func firstString(value any, paths ...[]string) string {
	for _, path := range paths {
		if found := stringAt(value, path...); found != "" {
			return found
		}
	}
	return ""
}

func compactJSON(value any) string {
	if value == nil {
		return "<nil>"
	}
	data, err := json.Marshal(value)
	if err != nil {
		return fmt.Sprintf("%v", value)
	}
	return string(data)
}

func arrayIncludesString(value any, expected string) bool {
	for _, item := range asArray(value) {
		if item == expected {
			return true
		}
	}
	return false
}

func countEventsOfType(root map[string]any, eventType string) int {
	count := 0
	events := arrayAt(root, "data", "events")
	if len(events) == 0 {
		events = arrayAt(root, "events")
	}
	for _, event := range events {
		if stringAt(event, "type") == eventType {
			count++
		}
	}
	return count
}

func jsonHasDetail(value map[string]any) bool {
	if value == nil {
		return false
	}
	return valueAt(value, "detail") != nil
}

func statusIn(status int, statuses ...int) bool {
	for _, allowed := range statuses {
		if status == allowed {
			return true
		}
	}
	return false
}
