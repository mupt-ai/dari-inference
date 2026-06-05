package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
)

type e2eTestFunc func(context.Context, *testEnv) error

var e2eTests = map[string]e2eTestFunc{
	"cli-deploy-and-agent-inspection":        testCLIDeployAndAgentInspection,
	"cli-init-and-redeploy":                  testCLIInitAndRedeploy,
	"cli-session-references-and-stdin":       testCLISessionReferencesAndStdin,
	"session-runtime-and-files":              testSessionRuntimeAndFiles,
	"api-idempotency-and-message-ordering":   testAPIIdempotencyAndMessageOrdering,
	"api-validation-errors":                  testAPIValidationErrors,
	"workspace-archive-boundaries":           testWorkspaceArchiveBoundaries,
	"webhooks-and-external-tools":            testWebhooksAndExternalTools,
	"webhook-retry-and-idempotency":          testWebhookRetryAndIdempotency,
	"webhook-event-subscriptions":            testWebhookEventSubscriptions,
	"external-tool-error-result":             testExternalToolErrorResult,
	"bundle-validation-failures":             testBundleValidationFailures,
	"custom-runtime-server":                  testCustomRuntimeServer,
	"claude-agent-sdk-custom-runtime-server": testClaudeAgentSDKCustomRuntime,
}

func main() {
	if err := runE2E(context.Background()); err != nil {
		fatal(err)
	}
}

func runE2E(ctx context.Context) error {
	env, err := loadTestEnv()
	if err != nil {
		return err
	}

	testIDs, err := readTestIDs(envOr("E2E_TEST_LIST", filepath.Join(env.repoRoot, "e2e", "tests.txt")))
	if err != nil {
		return err
	}
	for _, id := range testIDs {
		runTest, ok := e2eTests[id]
		if !ok {
			return fmt.Errorf("unknown e2e test %q", id)
		}
		fmt.Printf("==> %s\n", id)
		if err := runTest(ctx, env); err != nil {
			return fmt.Errorf("%s failed: %w", id, err)
		}
	}
	return nil
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}
