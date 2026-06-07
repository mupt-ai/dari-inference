package main

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

func TestE2E(t *testing.T) {
	for _, key := range []string{"E2E_TMPDIR", "DARI_API_URL", "DARI_API_KEY", "DARI_CLI_BIN"} {
		if os.Getenv(key) == "" {
			t.Skip("skipping full e2e scenario; set E2E_TMPDIR, DARI_API_URL, DARI_API_KEY, and DARI_CLI_BIN to run")
		}
	}
	env, err := loadTestEnv()
	if err != nil {
		t.Fatal(err)
	}

	testIDs, err := readTestIDs(envOr("E2E_TEST_LIST", filepath.Join(env.repoRoot, "e2e", "tests.txt")))
	if err != nil {
		t.Fatal(err)
	}

	ctx := context.Background()
	for _, id := range testIDs {
		id := id
		t.Run(id, func(t *testing.T) {
			t.Setenv("DARI_CONFIG_DIR", env.configDir)
			if err := os.MkdirAll(env.configDir, 0o755); err != nil {
				t.Fatal(err)
			}
			runTest, ok := e2eTests[id]
			if !ok {
				t.Fatalf("unknown e2e test %q", id)
			}
			if err := runTest(ctx, env); err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestValueAtRequiresExactPath(t *testing.T) {
	t.Parallel()

	root := map[string]any{
		"detail": "unauthorized",
		"id":     "top-level-id",
		"data": map[string]any{
			"id": "nested-id",
			"items": []any{
				map[string]any{"id": "first-item"},
			},
		},
	}

	tests := []struct {
		name string
		root map[string]any
		path []string
		want any
	}{
		{
			name: "nested value",
			path: []string{"data", "id"},
			want: "nested-id",
		},
		{
			name: "array index",
			path: []string{"data", "items", "0", "id"},
			want: "first-item",
		},
		{
			name: "missing key",
			path: []string{"data", "missing_id"},
			want: nil,
		},
		{
			name: "missing data envelope does not fall through to top level",
			root: map[string]any{
				"detail": "unauthorized",
				"id":     "top-level-id",
			},
			path: []string{"data", "id"},
			want: nil,
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()

			value := root
			if tt.root != nil {
				value = tt.root
			}

			if got := valueAt(value, tt.path...); got != tt.want {
				t.Fatalf("valueAt(root, %v) = %v, want %v", tt.path, got, tt.want)
			}
		})
	}
}

func TestWithDataEnvelope(t *testing.T) {
	t.Parallel()

	t.Run("wraps top level CLI output", func(t *testing.T) {
		t.Parallel()

		response := map[string]any{
			"agent_id":   "agt_123",
			"version_id": "ver_123",
		}

		wrapped := withDataEnvelope(response)
		if got := stringAt(wrapped, "data", "agent_id"); got != "agt_123" {
			t.Fatalf("stringAt(wrapped, data, agent_id) = %q, want %q", got, "agt_123")
		}
		if got := stringAt(wrapped, "agent_id"); got != "agt_123" {
			t.Fatalf("stringAt(wrapped, agent_id) = %q, want %q", got, "agt_123")
		}
	})

	t.Run("preserves existing API envelope", func(t *testing.T) {
		t.Parallel()

		response := map[string]any{
			"data": map[string]any{
				"id": "agt_123",
			},
		}

		wrapped := withDataEnvelope(response)
		if got := stringAt(wrapped, "data", "id"); got != "agt_123" {
			t.Fatalf("stringAt(wrapped, data, id) = %q, want %q", got, "agt_123")
		}
	})
}

func TestParseSuccessJSONAddsDataEnvelope(t *testing.T) {
	t.Parallel()

	response, err := parseSuccessJSON([]byte(`{"id":"sess_123","status":"idle"}`))
	if err != nil {
		t.Fatal(err)
	}
	if got := stringAt(response, "data", "id"); got != "sess_123" {
		t.Fatalf("stringAt(response, data, id) = %q, want %q", got, "sess_123")
	}
	if got := stringAt(response, "status"); got != "idle" {
		t.Fatalf("stringAt(response, status) = %q, want %q", got, "idle")
	}
}
