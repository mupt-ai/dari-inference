package main

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

type dariRunOptions struct {
	input        io.Reader
	extraEnv     []string
	allowFailure bool
}

func (env *testEnv) deployBundle(ctx context.Context, sourceDir string, bundleName string, outputFile string) (map[string]any, error) {
	bundleCopyDir := filepath.Join(env.tempDir, "bundles", bundleName)
	if err := os.RemoveAll(bundleCopyDir); err != nil {
		return nil, err
	}
	if err := copyDirectory(sourceDir, bundleCopyDir); err != nil {
		return nil, err
	}
	return env.runDariJSON(ctx, outputFile, "deploy", "--quiet", bundleCopyDir)
}

func (env *testEnv) runDariJSON(ctx context.Context, outputFile string, args ...string) (map[string]any, error) {
	return env.runDariJSONCommand(ctx, outputFile, dariRunOptions{}, args...)
}

func (env *testEnv) runDariJSONWithEnv(ctx context.Context, outputFile string, extraEnv []string, args ...string) (map[string]any, error) {
	return env.runDariJSONCommand(ctx, outputFile, dariRunOptions{extraEnv: extraEnv}, args...)
}

func (env *testEnv) runDariJSONCommand(ctx context.Context, outputFile string, options dariRunOptions, args ...string) (map[string]any, error) {
	output, err := env.runDariCommand(ctx, args, options)
	if err != nil {
		return nil, err
	}
	if err := os.WriteFile(outputFile, output, 0o644); err != nil {
		return nil, err
	}
	return parseSuccessJSON(output)
}

func (env *testEnv) runDari(ctx context.Context, args ...string) ([]byte, error) {
	return env.runDariCommand(ctx, args, dariRunOptions{})
}

func (env *testEnv) runDariCommand(ctx context.Context, args []string, options dariRunOptions) ([]byte, error) {
	command := exec.CommandContext(ctx, env.cliBin, args...)
	command.Dir = env.repoRoot
	command.Stdin = options.input
	command.Env = append(os.Environ(),
		"DARI_API_URL="+env.apiURL,
		"DARI_API_KEY="+env.apiKey,
		"DARI_CONFIG_DIR="+env.configDir,
		"DARI_DISABLE_UPDATE_CHECK=1",
	)
	command.Env = append(command.Env, options.extraEnv...)
	output, err := command.CombinedOutput()
	if err != nil && !options.allowFailure {
		return nil, fmt.Errorf("dari %s failed: %w\n%s", strings.Join(args, " "), err, string(output))
	}
	return output, err
}

func (env *testEnv) runDariWithInput(ctx context.Context, input []byte, args ...string) ([]byte, error) {
	return env.runDariCommand(ctx, args, dariRunOptions{
		input: bytes.NewReader(input),
	})
}

func (env *testEnv) runDariExpectError(ctx context.Context, args ...string) ([]byte, error) {
	return env.runDariCommand(ctx, args, dariRunOptions{
		allowFailure: true,
	})
}
