package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
)

func testBundleValidationFailures(ctx context.Context, env *testEnv) error {
	artifactDir := env.artifactDir("12_bundle_validation_failures")
	cases := []struct {
		name      string
		agentName string
		mutate    func(string) error
	}{
		{
			name:      "unknown-top-level-key",
			agentName: "invalid-unknown-top-level-pi",
			mutate: func(bundleDir string) error {
				return appendTextFile(filepath.Join(bundleDir, "dari.yml"), "\nunknown_e2e_field: true\n")
			},
		},
		{
			name:      "unknown-built-in-tool",
			agentName: "invalid-built-in-pi",
			mutate: func(bundleDir string) error {
				return replaceTextInFile(filepath.Join(bundleDir, "dari.yml"), "  - ls\n", "  - teleport\n")
			},
		},
		{
			name:      "undeclared-extension-folder",
			agentName: "invalid-undeclared-extension-pi",
			mutate: func(bundleDir string) error {
				dir := filepath.Join(bundleDir, "extensions", "undeclared")
				if err := os.MkdirAll(dir, 0o755); err != nil {
					return err
				}
				return os.WriteFile(filepath.Join(dir, "index.js"), []byte("export default function () {}\n"), 0o644)
			},
		},
		{
			name:      "external-tool-missing-schema",
			agentName: "invalid-missing-schema-pi",
			mutate: func(bundleDir string) error {
				return os.Remove(filepath.Join(bundleDir, "tools", "external_lookup", "input.schema.json"))
			},
		},
	}

	for _, tc := range cases {
		bundleDir, err := env.copyFixtureWithName(filepath.Join(env.tempDir, "invalid-bundles", tc.name), tc.agentName)
		if err != nil {
			return err
		}
		if err := tc.mutate(bundleDir); err != nil {
			return err
		}
		output, err := env.runDariExpectError(ctx, "deploy", "--quiet", bundleDir)
		if err == nil {
			return fmt.Errorf("%s deploy unexpectedly succeeded: %s", tc.name, string(output))
		}
		if writeErr := os.WriteFile(filepath.Join(artifactDir, tc.name+".txt"), output, 0o644); writeErr != nil {
			return writeErr
		}
		agents, err := env.runDariJSON(ctx, filepath.Join(artifactDir, tc.name+"-agents.json"), "agent", "list")
		if err != nil {
			return err
		}
		if arrayHasObjectWithFields(valueAt(agents, "data", "agents"), map[string]any{"name": tc.agentName}) {
			return fmt.Errorf("%s published an invalid agent: %s", tc.name, compactJSON(agents))
		}
	}
	return nil
}
