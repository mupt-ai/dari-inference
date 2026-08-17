export const DEFAULT_HARBOR_DATASET = "dari-ai/nextjs-selfbench";
export const HARBOR_WORKDIR = "/app";
// The official verifier builds the playwright harness and runs the held-out
// test twice (determinism check) with infrastructure retries, so it needs far
// more headroom than a SWE-bench eval script.
export const DEFAULT_HARBOR_TEST_TIMEOUT_MS = 60 * 60 * 1_000;
export const DEFAULT_HARBOR_IMAGE_BUILD_CONCURRENCY = 5;
export const HARBOR_TASK_SOURCE = "harbor";
