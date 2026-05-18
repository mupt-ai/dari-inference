//go:build contract

package httpcontracts

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

const (
	defaultTimeout = 5 * time.Minute

	contractSnapshotDeploySessionFlow   = "testdata/deploy_session_flow.contract.json"
	contractSnapshotCommonErrorResponse = "testdata/common_error_responses.contract.json"
)

type testEnv struct {
	baseURL     string
	apiKey      string
	otherAPIKey string
	client      *http.Client
}

type recorder struct {
	env          testEnv
	interactions []interaction
}

func TestDeploySessionFlowContract(t *testing.T) {
	env := loadEnv(t)
	rec := newRecorder(env)
	bundle := buildSourceBundleArchive(t)
	bundleSHA := sha256.Sum256(bundle)

	reserved := rec.authenticatedJSON(
		t,
		"reserve_source_snapshot",
		http.MethodPost,
		"/v1/source-snapshots",
		map[string]any{
			"format":     "tar.gz",
			"sha256":     hex.EncodeToString(bundleSHA[:]),
			"size_bytes": len(bundle),
			"metadata": map[string]any{
				"commit_sha": "0123456789abcdef0123456789abcdef01234567",
				"git_dirty":  false,
				"origin":     "local_cli",
			},
		},
		http.StatusCreated,
	)
	sourceSnapshotID := stringField(t, reserved, "source_snapshot_id")
	uploadURL := stringField(t, reserved, "upload_url")

	rec.rawUpload(
		t,
		"upload_source_bundle",
		uploadURL,
		stringMapField(t, reserved, "upload_headers"),
		bundle,
		http.StatusOK,
	)

	rec.authenticatedJSON(
		t,
		"finalize_source_snapshot",
		http.MethodPost,
		"/v1/source-snapshots/"+sourceSnapshotID+"/finalize",
		nil,
		http.StatusOK,
	)
	rec.authenticatedJSON(
		t,
		"fetch_source_snapshot_manifest",
		http.MethodGet,
		"/v1/source-snapshots/"+sourceSnapshotID+"/manifest",
		nil,
		http.StatusOK,
	)

	createdAgent := rec.authenticatedJSON(
		t,
		"create_agent",
		http.MethodPost,
		"/v1/agents",
		map[string]any{
			"name":               "contract-snapshot-agent",
			"source_snapshot_id": sourceSnapshotID,
		},
		http.StatusCreated,
	)
	agentID := stringField(t, createdAgent, "agent_id")
	if agentID == "" {
		agentID = stringField(t, createdAgent, "id")
	}

	rec.authenticatedJSON(t, "list_agents", http.MethodGet, "/v1/agents", nil, http.StatusOK)
	rec.authenticatedJSON(
		t,
		"list_agent_versions",
		http.MethodGet,
		"/v1/agents/"+agentID+"/versions",
		nil,
		http.StatusOK,
	)

	createdSession := rec.authenticatedJSON(
		t,
		"create_session",
		http.MethodPost,
		"/v1/agents/"+agentID+"/sessions",
		map[string]any{
			"name":            "contract snapshot session",
			"internet_access": false,
			"llm_api_key":     "contract-test-llm-key",
			"metadata": map[string]any{
				"contract": "deploy_session_flow",
			},
		},
		http.StatusCreated,
	)
	sessionID := stringField(t, createdSession, "id")

	rec.authenticatedJSON(
		t,
		"fetch_session",
		http.MethodGet,
		"/v1/sessions/"+sessionID,
		nil,
		http.StatusOK,
	)
	rec.authenticatedJSON(
		t,
		"send_user_message_session_event",
		http.MethodPost,
		"/v1/sessions/"+sessionID+"/events",
		map[string]any{
			"type": "user.message",
			"content": []map[string]any{
				{
					"type": "text",
					"text": "Summarize this contract test fixture.",
				},
			},
			"metadata": map[string]any{
				"source": "http-contracts",
			},
		},
		http.StatusAccepted,
	)
	rec.authenticatedJSON(
		t,
		"list_session_events",
		http.MethodGet,
		"/v1/sessions/"+sessionID+"/events",
		nil,
		http.StatusOK,
	)
	rec.authenticatedJSON(
		t,
		"list_session_messages",
		http.MethodGet,
		"/v1/sessions/"+sessionID+"/messages",
		nil,
		http.StatusOK,
	)

	compareContractSnapshot(t, contractSnapshotDeploySessionFlow, normalizeTranscript(rec.interactions))
}

func TestCommonErrorResponsesContract(t *testing.T) {
	env := loadEnv(t)
	if env.otherAPIKey == "" {
		t.Skip("DARI_OTHER_API_KEY is unset; skipping cross-principal error contract against this backend")
	}
	rec := newRecorder(env)

	rec.jsonRequest(
		t,
		"missing_auth",
		http.MethodGet,
		"/v1/agents",
		"",
		nil,
		http.StatusUnauthorized,
		true,
	)
	rec.authenticatedJSON(
		t,
		"unknown_agent",
		http.MethodGet,
		"/v1/agents/agt_contract_missing/versions",
		nil,
		http.StatusNotFound,
	)
	rec.authenticatedJSON(
		t,
		"unknown_session",
		http.MethodGet,
		"/v1/sessions/sess_contract_missing",
		nil,
		http.StatusNotFound,
	)
	rec.authenticatedJSON(
		t,
		"invalid_request_body",
		http.MethodPost,
		"/v1/source-snapshots",
		map[string]any{
			"format":     "tar.gz",
			"sha256":     "not-a-sha256",
			"size_bytes": 1,
		},
		http.StatusBadRequest,
	)

	bundle := buildSourceBundleArchive(t)
	bundleSHA := sha256.Sum256(bundle)
	reserved := rec.jsonRequest(
		t,
		"",
		http.MethodPost,
		"/v1/source-snapshots",
		env.apiKey,
		map[string]any{
			"format":     "tar.gz",
			"sha256":     hex.EncodeToString(bundleSHA[:]),
			"size_bytes": len(bundle),
		},
		http.StatusCreated,
		false,
	)
	rec.jsonRequest(
		t,
		"forbidden_cross_principal_access",
		http.MethodPost,
		"/v1/source-snapshots/"+stringField(t, reserved, "source_snapshot_id")+"/finalize",
		env.otherAPIKey,
		nil,
		http.StatusForbidden,
		true,
	)

	compareContractSnapshot(t, contractSnapshotCommonErrorResponse, normalizeTranscript(rec.interactions))
}

func loadEnv(t *testing.T) testEnv {
	t.Helper()

	baseURL := strings.TrimRight(strings.TrimSpace(os.Getenv("DARI_API_URL")), "/")
	if baseURL == "" {
		t.Skip("DARI_API_URL is unset; skipping HTTP contract tests against a running Dari API")
	}
	parsed, err := url.Parse(baseURL)
	if err != nil || parsed.Scheme == "" || parsed.Host == "" {
		t.Fatalf("DARI_API_URL must be an absolute URL, got %q", baseURL)
	}

	explicitAPIKey := strings.TrimSpace(os.Getenv("DARI_API_KEY"))
	apiKey := explicitAPIKey
	if apiKey == "" {
		apiKey = fmt.Sprintf("ct-%d-%s", time.Now().UnixNano(), sanitizeName(t.Name()))
	}

	otherAPIKey := strings.TrimSpace(os.Getenv("DARI_OTHER_API_KEY"))
	if otherAPIKey == "" && explicitAPIKey == "" {
		otherAPIKey = fmt.Sprintf("co-%d-%s", time.Now().UnixNano(), sanitizeName(t.Name()))
	}

	return testEnv{
		baseURL:     baseURL,
		apiKey:      apiKey,
		otherAPIKey: otherAPIKey,
		client:      &http.Client{Timeout: defaultTimeout},
	}
}

func newRecorder(env testEnv) *recorder {
	return &recorder{env: env, interactions: []interaction{}}
}

func (r *recorder) authenticatedJSON(
	t *testing.T,
	name string,
	method string,
	requestPath string,
	body any,
	wantStatus int,
) map[string]any {
	t.Helper()
	return r.jsonRequest(t, name, method, requestPath, r.env.apiKey, body, wantStatus, true)
}

func (r *recorder) jsonRequest(
	t *testing.T,
	name string,
	method string,
	requestPath string,
	bearerToken string,
	body any,
	wantStatus int,
	record bool,
) map[string]any {
	t.Helper()

	var reader io.Reader
	if body != nil {
		payload, err := json.Marshal(body)
		if err != nil {
			t.Fatalf("%s: marshal request body: %v", name, err)
		}
		reader = bytes.NewReader(payload)
	}

	req, err := http.NewRequest(method, r.env.baseURL+requestPath, reader)
	if err != nil {
		t.Fatalf("%s: build request: %v", name, err)
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", "dari-http-contracts")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if bearerToken != "" {
		req.Header.Set("Authorization", "Bearer "+bearerToken)
	}

	resp, err := r.env.client.Do(req)
	if err != nil {
		t.Fatalf("%s: send request: %v", name, err)
	}
	defer resp.Body.Close()

	decoded := decodeJSONResponseBody(t, name, resp.Body)
	if record {
		r.interactions = append(r.interactions, interaction{
			Name:   name,
			Method: method,
			Path:   requestPath,
			Status: resp.StatusCode,
			Body:   decoded,
		})
	}
	if resp.StatusCode != wantStatus {
		pretty, _ := json.MarshalIndent(decoded, "", "  ")
		t.Fatalf("%s: status %d, want %d; body:\n%s", name, resp.StatusCode, wantStatus, pretty)
	}
	return objectBody(t, name, decoded)
}

func (r *recorder) rawUpload(
	t *testing.T,
	name string,
	uploadURL string,
	headers map[string]string,
	body []byte,
	wantStatus int,
) {
	t.Helper()

	req, err := http.NewRequest(http.MethodPut, uploadURL, bytes.NewReader(body))
	if err != nil {
		t.Fatalf("%s: build upload request: %v", name, err)
	}
	for key, value := range headers {
		req.Header.Set(key, value)
	}
	resp, err := r.env.client.Do(req)
	if err != nil {
		t.Fatalf("%s: send upload request: %v", name, err)
	}
	defer resp.Body.Close()

	decoded := decodeUploadResponseBody(t, name, resp.Body)
	r.interactions = append(r.interactions, interaction{
		Name:   name,
		Method: http.MethodPut,
		Path:   uploadURL,
		Status: resp.StatusCode,
		Body:   decoded,
	})
	if resp.StatusCode != wantStatus {
		pretty, _ := json.MarshalIndent(decoded, "", "  ")
		t.Fatalf("%s: status %d, want %d; body:\n%s", name, resp.StatusCode, wantStatus, pretty)
	}
}

func decodeJSONResponseBody(t *testing.T, name string, body io.Reader) any {
	t.Helper()

	raw := readResponseBody(t, name, body)
	if len(bytes.TrimSpace(raw)) == 0 {
		return map[string]any{}
	}

	var decoded any
	if err := json.Unmarshal(raw, &decoded); err != nil {
		t.Fatalf("%s: decode JSON response body: %v; body:\n%s", name, err, strings.TrimSpace(string(raw)))
	}
	return decoded
}

func decodeUploadResponseBody(t *testing.T, name string, body io.Reader) any {
	t.Helper()

	raw := readResponseBody(t, name, body)
	if len(bytes.TrimSpace(raw)) == 0 {
		return map[string]any{}
	}

	var decoded any
	if err := json.Unmarshal(raw, &decoded); err != nil {
		return map[string]any{"raw": strings.TrimSpace(string(raw))}
	}
	return decoded
}

func readResponseBody(t *testing.T, name string, body io.Reader) []byte {
	t.Helper()

	raw, err := io.ReadAll(body)
	if err != nil {
		t.Fatalf("%s: read response body: %v", name, err)
	}
	return raw
}

func objectBody(t *testing.T, name string, decoded any) map[string]any {
	t.Helper()
	if decoded == nil {
		return map[string]any{}
	}
	obj, ok := decoded.(map[string]any)
	if !ok {
		t.Fatalf("%s: expected JSON object response, got %T", name, decoded)
	}
	return obj
}

func stringField(t *testing.T, obj map[string]any, field string) string {
	t.Helper()
	value, ok := obj[field]
	if !ok || value == nil {
		return ""
	}
	text, ok := value.(string)
	if !ok {
		t.Fatalf("field %q is %T, want string", field, value)
	}
	return text
}

func stringMapField(t *testing.T, obj map[string]any, field string) map[string]string {
	t.Helper()
	value, ok := obj[field]
	if !ok || value == nil {
		return map[string]string{}
	}
	raw, ok := value.(map[string]any)
	if !ok {
		t.Fatalf("field %q is %T, want object", field, value)
	}
	out := make(map[string]string, len(raw))
	for key, item := range raw {
		text, ok := item.(string)
		if !ok {
			t.Fatalf("field %q.%s is %T, want string", field, key, item)
		}
		out[key] = text
	}
	return out
}

func buildSourceBundleArchive(t *testing.T) []byte {
	t.Helper()

	files := []archiveFile{
		{
			name: "dari.yml",
			body: strings.Join([]string{
				"name: contract-snapshot-agent",
				"harness: pi",
				"instructions:",
				"  system: prompts/system.md",
				"llm:",
				"  model: contract-test-model",
				"  provider: openai",
				"  base_url: https://llm.example.invalid/v1",
				"built_in_tools:",
				"  - read",
				"  - bash",
				"",
			}, "\n"),
		},
		{
			name: "prompts/system.md",
			body: "You are a deterministic HTTP contract test fixture.\n",
		},
		{
			name: "README.md",
			body: "fixture for Dari Agent Host HTTP contract tests\n",
		},
	}

	var buffer bytes.Buffer
	gzipWriter, err := gzip.NewWriterLevel(&buffer, gzip.BestCompression)
	if err != nil {
		t.Fatalf("create gzip writer: %v", err)
	}
	gzipWriter.Name = ""
	gzipWriter.ModTime = time.Unix(0, 0).UTC()

	tarWriter := tar.NewWriter(gzipWriter)
	for _, file := range files {
		payload := []byte(file.body)
		header := &tar.Header{
			Name:    file.name,
			Mode:    0o644,
			Size:    int64(len(payload)),
			ModTime: time.Unix(0, 0).UTC(),
		}
		if err := tarWriter.WriteHeader(header); err != nil {
			t.Fatalf("write tar header %s: %v", file.name, err)
		}
		if _, err := tarWriter.Write(payload); err != nil {
			t.Fatalf("write tar payload %s: %v", file.name, err)
		}
	}
	if err := tarWriter.Close(); err != nil {
		t.Fatalf("close tar writer: %v", err)
	}
	if err := gzipWriter.Close(); err != nil {
		t.Fatalf("close gzip writer: %v", err)
	}
	return buffer.Bytes()
}

type archiveFile struct {
	name string
	body string
}

func compareContractSnapshot(t *testing.T, path string, value any) {
	t.Helper()

	got := marshalContractSnapshot(t, value)

	if os.Getenv("UPDATE_CONTRACT_SNAPSHOTS") == "1" {
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatalf("create contract snapshot directory: %v", err)
		}
		if err := os.WriteFile(path, got, 0o644); err != nil {
			t.Fatalf("write contract snapshot file %s: %v", path, err)
		}
		return
	}

	want, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read contract snapshot file %s: %v (run UPDATE_CONTRACT_SNAPSHOTS=1 go test ./... to create it)", path, err)
	}
	if !bytes.Equal(got, want) {
		t.Fatalf("contract snapshot mismatch for %s (run UPDATE_CONTRACT_SNAPSHOTS=1 go test ./... to refresh)\n--- got ---\n%s", path, got)
	}
}

func marshalContractSnapshot(t *testing.T, value any) []byte {
	t.Helper()

	var buffer bytes.Buffer
	encoder := json.NewEncoder(&buffer)
	encoder.SetEscapeHTML(false)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(value); err != nil {
		t.Fatalf("marshal normalized transcript: %v", err)
	}
	return buffer.Bytes()
}

func sanitizeName(name string) string {
	name = strings.ToLower(name)
	replacer := regexp.MustCompile(`[^a-z0-9]+`)
	name = replacer.ReplaceAllString(name, "-")
	name = strings.Trim(name, "-")
	if name == "" {
		return "contract"
	}
	return name
}
