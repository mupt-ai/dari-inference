package main

import (
	"archive/zip"
	"bytes"
	"context"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
)

type fixtureDeployRequest struct {
	ArtifactDir string
	BundleName  string
	AgentName   string
	OutputName  string
}

func (env *testEnv) deployFixtureWithName(ctx context.Context, request fixtureDeployRequest) (map[string]any, error) {
	bundleDir, err := env.copyFixtureWithName(filepath.Join(env.tempDir, "bundles", request.BundleName), request.AgentName)
	if err != nil {
		return nil, err
	}
	return env.runDariJSON(ctx, filepath.Join(request.ArtifactDir, request.OutputName), "deploy", "--quiet", bundleDir)
}

func (env *testEnv) copyFixtureWithName(destinationDir string, agentName string) (string, error) {
	if err := os.RemoveAll(destinationDir); err != nil {
		return "", err
	}
	sourceDir := filepath.Join(env.repoRoot, "e2e", "fixtures", "agents", "public-workflow-pi")
	if err := copyDirectory(sourceDir, destinationDir); err != nil {
		return "", err
	}
	if err := replaceTextInFile(filepath.Join(destinationDir, "dari.yml"), "name: public-workflow-pi\n", "name: "+agentName+"\n"); err != nil {
		return "", err
	}
	return destinationDir, nil
}

func copyDirectory(sourceDir string, destinationDir string) error {
	return filepath.WalkDir(sourceDir, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		relative, err := filepath.Rel(sourceDir, path)
		if err != nil {
			return err
		}
		target := filepath.Join(destinationDir, relative)
		if entry.IsDir() {
			return os.MkdirAll(target, 0o755)
		}
		info, err := entry.Info()
		if err != nil {
			return err
		}
		sourceFile, err := os.Open(path)
		if err != nil {
			return err
		}
		defer sourceFile.Close()
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return err
		}
		targetFile, err := os.OpenFile(target, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, info.Mode().Perm())
		if err != nil {
			return err
		}
		defer targetFile.Close()
		_, err = io.Copy(targetFile, sourceFile)
		return err
	})
}

func readZipFile(data []byte, name string) ([]byte, error) {
	reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return nil, err
	}
	for _, file := range reader.File {
		if file.Name != name {
			continue
		}
		readCloser, err := file.Open()
		if err != nil {
			return nil, err
		}
		defer readCloser.Close()
		return io.ReadAll(readCloser)
	}
	return nil, fmt.Errorf("zip archive did not include %s", name)
}

func appendTextFile(path string, text string) error {
	file, err := os.OpenFile(path, os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		return err
	}
	defer file.Close()
	_, err = file.WriteString(text)
	return err
}

func replaceTextInFile(path string, old string, replacement string) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	text := string(data)
	if !strings.Contains(text, old) {
		return fmt.Errorf("%s did not contain %q", path, old)
	}
	text = strings.Replace(text, old, replacement, 1)
	return os.WriteFile(path, []byte(text), 0o644)
}

func unsafeZipEntryName(data []byte) string {
	reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return "<invalid zip>"
	}
	for _, file := range reader.File {
		name := file.Name
		if strings.HasPrefix(name, "/") || strings.Contains(name, "..") {
			return name
		}
	}
	return ""
}
