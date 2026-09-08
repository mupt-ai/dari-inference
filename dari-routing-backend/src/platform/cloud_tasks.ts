import { googleMetadataAccessToken } from "./google_metadata";

const CREATE_TASK_ATTEMPT_TIMEOUT_MS = 600;
const CREATE_TASK_RETRY_DELAY_MS = 50;
const CREATE_TASK_ATTEMPTS = 2;

/** Enqueue the exact canonical payload under a deterministic task identity. */
export async function enqueueRoutingBillingFinalizationTask(
  requestId: string,
  serializedPayload: string,
): Promise<void> {
  const config = taskConfigFromEnvironment();
  const taskName = `${config.queuePath}/tasks/routing-billing-finalize-${taskId(requestId)}`;
  let lastError: unknown;

  for (let attempt = 1; attempt <= CREATE_TASK_ATTEMPTS; attempt += 1) {
    try {
      const accessToken = await googleMetadataAccessToken();
      const signal = AbortSignal.timeout(CREATE_TASK_ATTEMPT_TIMEOUT_MS);
      const response = await fetch(
        `https://cloudtasks.googleapis.com/v2/${config.queuePath}/tasks`,
        {
          method: "POST",
          headers: {
            Accept: "application/json",
            Authorization: `Bearer ${accessToken}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            task: {
              name: taskName,
              dispatchDeadline: "30s",
              httpRequest: {
                // The queue's ALWAYS overrides replace URI, path, method,
                // headers, and OIDC identity. This inert URL only satisfies
                // the CreateTask REST shape; the runtime cannot choose where
                // the task is delivered or which identity signs it.
                httpMethod: "POST",
                url: "https://cloudtasks.invalid/",
                body: Buffer.from(serializedPayload, "utf8").toString("base64"),
              },
            },
          }),
          signal,
        },
      );
      // A 409 means this exact task identity is already queued, which is what
      // makes a retried enqueue safe.
      if (response.ok || response.status === 409) return;
      if (!isRetryableStatus(response.status)) {
        throw new NonRetryableCreateTaskError(
          `Cloud Tasks rejected billing finalization with HTTP ${response.status}.`,
        );
      }
      lastError = new Error(
        `Cloud Tasks billing finalization enqueue failed with HTTP ${response.status}.`,
      );
    } catch (error) {
      if (error instanceof NonRetryableCreateTaskError) throw error;
      lastError = error;
    }
    if (attempt < CREATE_TASK_ATTEMPTS) {
      await Bun.sleep(CREATE_TASK_RETRY_DELAY_MS);
    }
  }
  throw lastError instanceof Error
    ? lastError
    : new Error("Cloud Tasks billing finalization enqueue failed.");
}

class NonRetryableCreateTaskError extends Error {
  readonly name = "NonRetryableCreateTaskError";
}

function taskConfigFromEnvironment(): {
  queuePath: string;
} {
  const project = pathSegment("GOOGLE_CLOUD_PROJECT");
  const location = pathSegment("BILLING_TASKS_LOCATION");
  const queue = pathSegment("BILLING_FINALIZATION_TASK_QUEUE");
  return {
    queuePath: `projects/${project}/locations/${location}/queues/${queue}`,
  };
}

function taskId(requestId: string): string {
  if (!/^[A-Za-z0-9_-]{1,400}$/.test(requestId)) {
    throw new Error("Routing request ID cannot be used as a Cloud Tasks identity.");
  }
  return requestId;
}

function requiredEnvironment(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`${name} is not configured.`);
  return value;
}

function pathSegment(name: string): string {
  const value = requiredEnvironment(name);
  if (!/^[A-Za-z0-9_-]+$/.test(value)) {
    throw new Error(`${name} must be one Cloud resource path segment.`);
  }
  return value;
}

function isRetryableStatus(status: number): boolean {
  return status === 429 || status >= 500;
}
