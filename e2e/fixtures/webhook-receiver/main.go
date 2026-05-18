package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

type receiverState struct {
	mu                 sync.Mutex
	signingSecret      string
	failNextDeliveries int
	deliveries         []deliveryRecord
	submissions        []submissionRecord
}

type deliveryRecord struct {
	Verified          bool            `json:"verified"`
	VerificationError string          `json:"verification_error,omitempty"`
	ShapeOK           bool            `json:"shape_ok"`
	ShapeError        string          `json:"shape_error,omitempty"`
	Headers           deliveryHeaders `json:"headers"`
	Payload           map[string]any  `json:"payload"`
}

type deliveryHeaders struct {
	UserAgent string `json:"user_agent"`
	WebhookID string `json:"webhook_id"`
	Timestamp string `json:"timestamp"`
	Signature string `json:"signature"`
}

type submissionRecord struct {
	Status int    `json:"status"`
	OK     bool   `json:"ok"`
	Body   string `json:"body"`
}

func newReceiverState() *receiverState {
	return &receiverState{
		deliveries:  []deliveryRecord{},
		submissions: []submissionRecord{},
	}
}

func (state *receiverState) reset() {
	state.mu.Lock()
	defer state.mu.Unlock()

	state.signingSecret = ""
	state.failNextDeliveries = 0
	state.deliveries = []deliveryRecord{}
	state.submissions = []submissionRecord{}
}

func main() {
	port := envOr("PORT", "8090")
	apiKey := os.Getenv("DARI_API_KEY")
	state := newReceiverState()

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	})
	mux.HandleFunc("DELETE /_control/reset", func(w http.ResponseWriter, _ *http.Request) {
		state.reset()
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	})
	mux.HandleFunc("POST /_control/signing-secret", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			SigningSecret string `json:"signing_secret"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": err.Error()})
			return
		}
		if body.SigningSecret == "" {
			writeJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": "signing_secret is required"})
			return
		}
		state.mu.Lock()
		state.signingSecret = body.SigningSecret
		state.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	})
	mux.HandleFunc("POST /_control/fail-next-deliveries", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Count int `json:"count"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": err.Error()})
			return
		}
		if body.Count < 0 {
			writeJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": "count must be non-negative"})
			return
		}
		state.mu.Lock()
		state.failNextDeliveries = body.Count
		state.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "count": body.Count})
	})
	mux.HandleFunc("GET /_control/deliveries", func(w http.ResponseWriter, _ *http.Request) {
		state.mu.Lock()
		defer state.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]any{
			"deliveries":  state.deliveries,
			"submissions": state.submissions,
		})
	})
	mux.HandleFunc("POST /dari-webhook", func(w http.ResponseWriter, r *http.Request) {
		handleDariWebhook(w, r, state, apiKey)
	})

	server := &http.Server{
		Addr:              "0.0.0.0:" + port,
		Handler:           mux,
		ReadHeaderTimeout: 10 * time.Second,
	}
	log.Printf("e2e webhook receiver listening on %s", port)
	if err := server.ListenAndServe(); err != nil && err != http.ErrServerClosed {
		log.Fatal(err)
	}
}

func handleDariWebhook(w http.ResponseWriter, r *http.Request, state *receiverState, apiKey string) {
	rawBody, err := io.ReadAll(r.Body)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": err.Error()})
		return
	}
	var payload map[string]any
	if err := json.Unmarshal(rawBody, &payload); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": err.Error()})
		return
	}

	state.mu.Lock()
	signingSecret := state.signingSecret
	state.mu.Unlock()

	verified, verificationError := verifyWebhookSignature(r.Header, rawBody, signingSecret)
	payloadType := stringField(payload, "type")
	shapeOK, shapeError := true, ""
	if payloadType == "tool.call_requested" {
		shapeOK, shapeError = verifyExternalToolCallPayload(payload)
	}
	delivery := deliveryRecord{
		Verified:          verified,
		VerificationError: verificationError,
		ShapeOK:           shapeOK,
		ShapeError:        shapeError,
		Headers: deliveryHeaders{
			UserAgent: r.Header.Get("User-Agent"),
			WebhookID: r.Header.Get("Dari-Webhook-Id"),
			Timestamp: r.Header.Get("Dari-Webhook-Timestamp"),
			Signature: r.Header.Get("Dari-Webhook-Signature"),
		},
		Payload: payload,
	}

	state.mu.Lock()
	shouldFailDelivery := state.failNextDeliveries > 0
	if shouldFailDelivery {
		state.failNextDeliveries--
	}
	state.deliveries = append(state.deliveries, delivery)
	state.mu.Unlock()

	if !verified || !shapeOK {
		writeJSON(w, http.StatusBadRequest, delivery)
		return
	}
	if payloadType != "tool.call_requested" {
		writeJSON(w, http.StatusAccepted, map[string]any{"ok": true, "submitted": false})
		return
	}
	if shouldFailDelivery {
		writeJSON(w, http.StatusServiceUnavailable, map[string]any{"ok": false, "error": "configured_delivery_failure"})
		return
	}

	result := map[string]any{
		"type":         "tool.result_submitted",
		"message_id":   stringField(payload, "message_id"),
		"tool_call_id": stringField(payload, "tool_call_id"),
		"is_error":     false,
		"result": map[string]any{
			"matches":      []string{"webhook-result-e2e"},
			"echoed_query": stringField(mapField(payload, "arguments"), "query"),
		},
	}
	resultBody, err := json.Marshal(result)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]any{"ok": false, "error": err.Error()})
		return
	}
	request, err := http.NewRequest(http.MethodPost, stringField(payload, "submit_url"), bytes.NewReader(resultBody))
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]any{"ok": false, "error": err.Error()})
		return
	}
	request.Header.Set("Authorization", "Bearer "+apiKey)
	request.Header.Set("Content-Type", "application/json")

	response, err := http.DefaultClient.Do(request)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]any{"ok": false, "error": err.Error()})
		return
	}
	defer response.Body.Close()
	submitBody, err := io.ReadAll(response.Body)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]any{"ok": false, "error": err.Error()})
		return
	}
	submission := submissionRecord{
		Status: response.StatusCode,
		OK:     response.StatusCode >= 200 && response.StatusCode < 300,
		Body:   string(submitBody),
	}
	state.mu.Lock()
	state.submissions = append(state.submissions, submission)
	state.mu.Unlock()

	if !submission.OK {
		writeJSON(w, http.StatusBadGateway, map[string]any{
			"ok":     false,
			"error":  "result_submission_failed",
			"status": submission.Status,
			"body":   submission.Body,
		})
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]any{"ok": true, "submitted": true})
}

func verifyWebhookSignature(headers http.Header, rawBody []byte, signingSecret string) (bool, string) {
	if signingSecret == "" {
		return false, "missing_configured_signing_secret"
	}
	if headers.Get("User-Agent") != "Dari-Webhook/1.0" {
		return false, "unexpected_user_agent"
	}
	timestamp := headers.Get("Dari-Webhook-Timestamp")
	signature := headers.Get("Dari-Webhook-Signature")
	if timestamp == "" || !strings.HasPrefix(signature, "v1=") {
		return false, "missing_signature_headers"
	}
	unixSeconds, err := strconv.ParseInt(timestamp, 10, 64)
	if err != nil || unixSeconds <= 0 {
		return false, "invalid_timestamp"
	}
	ageSeconds := time.Since(time.Unix(unixSeconds, 0)).Abs().Seconds()
	if ageSeconds > 600 {
		return false, "stale_timestamp"
	}

	mac := hmac.New(sha256.New, []byte(signingSecret))
	mac.Write([]byte(timestamp + "."))
	mac.Write(rawBody)
	expected := "v1=" + hex.EncodeToString(mac.Sum(nil))
	if !hmac.Equal([]byte(expected), []byte(signature)) {
		return false, "invalid_signature"
	}
	return true, ""
}

func verifyExternalToolCallPayload(payload map[string]any) (bool, string) {
	for _, field := range []string{
		"id",
		"type",
		"session_id",
		"message_id",
		"tool_call_id",
		"tool_name",
		"expires_at",
		"submit_url",
	} {
		if stringField(payload, field) == "" {
			return false, "missing_" + field
		}
	}
	if stringField(payload, "type") != "tool.call_requested" {
		return false, "unexpected_type"
	}
	if stringField(payload, "tool_name") != "external_lookup" {
		return false, "unexpected_tool_name"
	}
	if stringField(mapField(payload, "arguments"), "query") == "" {
		return false, "missing_arguments_query"
	}
	if mapField(payload, "input_schema") == nil {
		return false, "missing_input_schema"
	}
	if mapField(payload, "output_schema") == nil {
		return false, "missing_output_schema"
	}
	if !strings.Contains(
		stringField(payload, "submit_url"),
		fmt.Sprintf("/v1/sessions/%s/events", stringField(payload, "session_id")),
	) {
		return false, "unexpected_submit_url"
	}
	return true, ""
}

func stringField(value map[string]any, field string) string {
	if value == nil {
		return ""
	}
	if found, ok := value[field].(string); ok {
		return found
	}
	return ""
}

func mapField(value map[string]any, field string) map[string]any {
	if value == nil {
		return nil
	}
	if found, ok := value[field].(map[string]any); ok {
		return found
	}
	return nil
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(body); err != nil {
		log.Printf("write json response: %v", err)
	}
}

func envOr(key string, fallback string) string {
	value := os.Getenv(key)
	if value == "" {
		return fallback
	}
	return value
}
