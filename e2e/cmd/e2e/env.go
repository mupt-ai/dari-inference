package main

import (
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type testEnv struct {
	repoRoot   string
	tempDir    string
	apiURL     string
	apiKey     string
	cliBin     string
	configDir  string
	webhookURL string
	httpClient *http.Client
}

func loadTestEnv() (*testEnv, error) {
	repoRoot := os.Getenv("REPO_ROOT")
	if repoRoot == "" {
		workingDirectory, err := os.Getwd()
		if err != nil {
			return nil, err
		}
		if filepath.Base(workingDirectory) == "e2e" {
			repoRoot = filepath.Dir(workingDirectory)
		} else {
			repoRoot = workingDirectory
		}
	}

	tempDir := os.Getenv("E2E_TMPDIR")
	apiURL := os.Getenv("DARI_API_URL")
	apiKey := os.Getenv("DARI_API_KEY")
	cliBin := os.Getenv("DARI_CLI_BIN")
	if tempDir == "" || apiURL == "" || apiKey == "" || cliBin == "" {
		return nil, errors.New("E2E_TMPDIR, DARI_API_URL, DARI_API_KEY, and DARI_CLI_BIN must be set")
	}

	return &testEnv{
		repoRoot:   repoRoot,
		tempDir:    tempDir,
		apiURL:     strings.TrimRight(apiURL, "/"),
		apiKey:     apiKey,
		cliBin:     cliBin,
		configDir:  envOr("DARI_CONFIG_DIR", filepath.Join(tempDir, "dari-config")),
		webhookURL: strings.TrimRight(os.Getenv("E2E_WEBHOOK_RECEIVER_URL"), "/"),
		httpClient: &http.Client{Timeout: 30 * time.Second},
	}, nil
}

func (env *testEnv) artifactDir(name string) string {
	dir := filepath.Join(env.tempDir, name)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		fatal(err)
	}
	return dir
}

func envOr(key string, fallback string) string {
	value := os.Getenv(key)
	if value == "" {
		return fallback
	}
	return value
}
