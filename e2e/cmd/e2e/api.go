package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"os"
	"path/filepath"
	"strings"
)

type apiResponse struct {
	Status int
	Header http.Header
	Body   []byte
	JSON   map[string]any
}

type apiPostJSONRequest struct {
	Path       string
	Payload    any
	Headers    map[string]string
	OutputFile string
}

type apiJSONRequest struct {
	Method     string
	Path       string
	Payload    any
	Headers    map[string]string
	Authorize  bool
	OutputFile string
}

type apiBytesRequest struct {
	Method     string
	Path       string
	Body       io.Reader
	Authorize  bool
	OutputFile string
	Configure  func(*http.Request)
}

func (env *testEnv) apiGetJSON(ctx context.Context, path string, outputFile string) (map[string]any, error) {
	body, err := env.apiGetBytes(ctx, path)
	if err != nil {
		return nil, err
	}
	if err := os.WriteFile(outputFile, body, 0o644); err != nil {
		return nil, err
	}
	return parseSuccessJSON(body)
}

func (env *testEnv) apiGetBytes(ctx context.Context, path string) ([]byte, error) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, env.apiURL+path, nil)
	if err != nil {
		return nil, err
	}
	request.Header.Set("Authorization", "Bearer "+env.apiKey)
	return env.sendHTTPRequest(request)
}

func (env *testEnv) apiGetString(ctx context.Context, path string, accept string) (string, error) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, env.apiURL+path, nil)
	if err != nil {
		return "", err
	}
	request.Header.Set("Authorization", "Bearer "+env.apiKey)
	request.Header.Set("Accept", accept)
	body, err := env.sendHTTPRequest(request)
	return string(body), err
}

func (env *testEnv) apiPostJSON(ctx context.Context, path string, payload any, outputFile string) (map[string]any, error) {
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, env.apiURL+path, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	request.Header.Set("Authorization", "Bearer "+env.apiKey)
	request.Header.Set("Content-Type", "application/json")
	responseBody, err := env.sendHTTPRequest(request)
	if err != nil {
		return nil, err
	}
	if err := os.WriteFile(outputFile, responseBody, 0o644); err != nil {
		return nil, err
	}
	return parseSuccessJSON(responseBody)
}

func (env *testEnv) uploadFile(ctx context.Context, path string, outputFile string) (map[string]any, error) {
	var body bytes.Buffer
	writer := multipart.NewWriter(&body)
	fileWriter, err := writer.CreateFormFile("file", filepath.Base(path))
	if err != nil {
		return nil, err
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	if _, err := io.Copy(fileWriter, file); err != nil {
		return nil, err
	}
	if err := writer.Close(); err != nil {
		return nil, err
	}

	request, err := http.NewRequestWithContext(ctx, http.MethodPost, env.apiURL+filesPath(), &body)
	if err != nil {
		return nil, err
	}
	request.Header.Set("Authorization", "Bearer "+env.apiKey)
	request.Header.Set("Content-Type", writer.FormDataContentType())
	responseBody, err := env.sendHTTPRequest(request)
	if err != nil {
		return nil, err
	}
	if err := os.WriteFile(outputFile, responseBody, 0o644); err != nil {
		return nil, err
	}
	return parseSuccessJSON(responseBody)
}

func (env *testEnv) sendHTTPRequest(request *http.Request) ([]byte, error) {
	response, err := env.httpClient.Do(request)
	if err != nil {
		return nil, err
	}
	defer response.Body.Close()
	body, err := io.ReadAll(response.Body)
	if err != nil {
		return nil, err
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return nil, fmt.Errorf("%s %s returned %d: %s", request.Method, request.URL.String(), response.StatusCode, string(body))
	}
	return body, nil
}

func (env *testEnv) apiPostJSONWithHeaders(ctx context.Context, request apiPostJSONRequest) (map[string]any, error) {
	response, err := env.apiRequestJSON(ctx, apiJSONRequest{
		Method:     http.MethodPost,
		Path:       request.Path,
		Payload:    request.Payload,
		Headers:    request.Headers,
		Authorize:  true,
		OutputFile: request.OutputFile,
	})
	if err != nil {
		return nil, err
	}
	if response.Status < 200 || response.Status >= 300 {
		return nil, fmt.Errorf("POST %s returned %d: %s", request.Path, response.Status, string(response.Body))
	}
	return parseSuccessJSON(response.Body)
}

func (env *testEnv) apiRequestJSON(ctx context.Context, request apiJSONRequest) (apiResponse, error) {
	var body io.Reader
	if request.Payload != nil {
		data, err := json.Marshal(request.Payload)
		if err != nil {
			return apiResponse{}, err
		}
		body = bytes.NewReader(data)
	}
	return env.apiRequestBytes(ctx, apiBytesRequest{
		Method:     request.Method,
		Path:       request.Path,
		Body:       body,
		Authorize:  request.Authorize,
		OutputFile: request.OutputFile,
		Configure: func(httpRequest *http.Request) {
			if request.Payload != nil {
				httpRequest.Header.Set("Content-Type", "application/json")
			}
			for key, value := range request.Headers {
				httpRequest.Header.Set(key, value)
			}
		},
	})
}

func (env *testEnv) apiRequestBytes(ctx context.Context, request apiBytesRequest) (apiResponse, error) {
	httpRequest, err := http.NewRequestWithContext(ctx, request.Method, env.apiURL+request.Path, request.Body)
	if err != nil {
		return apiResponse{}, err
	}
	if request.Authorize {
		httpRequest.Header.Set("Authorization", "Bearer "+env.apiKey)
	}
	if request.Configure != nil {
		request.Configure(httpRequest)
	}
	response, err := env.httpClient.Do(httpRequest)
	if err != nil {
		return apiResponse{}, err
	}
	defer response.Body.Close()
	responseBody, err := io.ReadAll(response.Body)
	if err != nil {
		return apiResponse{}, err
	}
	if request.OutputFile != "" {
		if err := os.WriteFile(request.OutputFile, responseBody, 0o644); err != nil {
			return apiResponse{}, err
		}
	}
	out := apiResponse{
		Status: response.StatusCode,
		Header: response.Header.Clone(),
		Body:   responseBody,
	}
	if strings.Contains(response.Header.Get("Content-Type"), "application/json") {
		_ = json.Unmarshal(responseBody, &out.JSON)
	}
	return out, nil
}
