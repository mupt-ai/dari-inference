"""Small, typed Cloud Tasks boundary for durable billing work."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import inspect
import json
import re
from typing import Any

from google.api_core import exceptions as google_exceptions
from google.api_core import retry as google_retry
from google.cloud import tasks_v2
from google.protobuf import duration_pb2


_QUEUE_COMPONENT = re.compile(r"^[a-zA-Z0-9_-]+$")
_TASK_COMPONENT = re.compile(r"^[a-zA-Z0-9_-]{1,500}$")
_REQUEST_TIMEOUT_SECONDS = 10.0
_RETRY_TIMEOUT_SECONDS = 1.0
_TRANSIENT_GOOGLE_ERRORS = (
    google_exceptions.TooManyRequests,
    google_exceptions.InternalServerError,
    google_exceptions.BadGateway,
    google_exceptions.ServiceUnavailable,
    google_exceptions.GatewayTimeout,
    google_exceptions.Aborted,
    google_exceptions.Unknown,
)
_CLOUD_TASKS_RETRY = google_retry.AsyncRetry(
    predicate=google_retry.if_exception_type(*_TRANSIENT_GOOGLE_ERRORS),
    initial=0.1,
    maximum=0.4,
    multiplier=4.0,
    timeout=_RETRY_TIMEOUT_SECONDS,
)


class CloudTasksError(RuntimeError):
    """Base class for Cloud Tasks failures."""


class CloudTasksAuthenticationError(CloudTasksError):
    """Cloud Tasks rejected the runtime identity or its permissions."""


class CloudTasksRequestError(CloudTasksError):
    """Cloud Tasks rejected a deterministic request."""


class CloudTasksTransientError(CloudTasksError):
    """Cloud Tasks remained unavailable after bounded retries."""


@dataclass(frozen=True, slots=True)
class CloudTaskQueue:
    """Fully qualified Cloud Tasks queue coordinates."""

    project_id: str
    location: str
    queue_id: str

    def __post_init__(self) -> None:
        for label, value in (
            ("project_id", self.project_id),
            ("location", self.location),
            ("queue_id", self.queue_id),
        ):
            if not _QUEUE_COMPONENT.fullmatch(value):
                raise ValueError(f"Invalid Cloud Tasks {label}.")

    @property
    def name(self) -> str:
        return (
            f"projects/{self.project_id}/locations/{self.location}"
            f"/queues/{self.queue_id}"
        )

    def task_name(self, task_id: str) -> str:
        if not _TASK_COMPONENT.fullmatch(task_id):
            raise ValueError("Invalid Cloud Tasks task_id.")
        return f"{self.name}/tasks/{task_id}"


@dataclass(frozen=True, slots=True)
class CloudTaskCreation:
    """Outcome of idempotently creating a named task."""

    task_name: str
    already_existed: bool


class CloudTasksGateway:
    """Create and inspect named JSON tasks on queue-locked HTTP targets."""

    def __init__(self, *, client: Any | None = None) -> None:
        self._client = (
            client if client is not None else tasks_v2.CloudTasksAsyncClient()
        )
        self._owns_client = client is None

    async def close(self) -> None:
        if not self._owns_client:
            return
        close_result = self._client.transport.close()
        if inspect.isawaitable(close_result):
            await close_result

    async def create_json_task(
        self,
        *,
        queue: CloudTaskQueue,
        task_id: str,
        payload: Mapping[str, object],
    ) -> CloudTaskCreation:
        """Create a named task; an existing task is the same successful outcome."""
        task_name = queue.task_name(task_id)
        request = tasks_v2.CreateTaskRequest(
            parent=queue.name,
            task=tasks_v2.Task(
                name=task_name,
                dispatch_deadline=duration_pb2.Duration(seconds=60),
                http_request=tasks_v2.HttpRequest(
                    http_method=tasks_v2.HttpMethod.POST,
                    # Terraform queue-level overrides replace this inert target,
                    # method, headers, and OIDC identity before dispatch.
                    url="https://invalid.example/queue-target-is-required",
                    headers={"Content-Type": "application/json"},
                    body=json.dumps(
                        dict(payload),
                        separators=(",", ":"),
                        sort_keys=True,
                    ).encode("utf-8"),
                ),
            ),
        )
        try:
            created = await self._client.create_task(
                request,
                retry=_CLOUD_TASKS_RETRY,
                timeout=_REQUEST_TIMEOUT_SECONDS,
            )
        except google_exceptions.AlreadyExists:
            return CloudTaskCreation(task_name=task_name, already_existed=True)
        except Exception as exc:
            raise _mapped_cloud_tasks_error(exc, operation="create task") from exc
        if created.name != task_name:
            raise CloudTasksRequestError(
                "Cloud Tasks create response did not contain the requested task name."
            )
        return CloudTaskCreation(task_name=task_name, already_existed=False)


def _mapped_cloud_tasks_error(
    error: Exception,
    *,
    operation: str,
) -> CloudTasksError:
    if isinstance(
        error,
        (google_exceptions.Unauthorized, google_exceptions.Forbidden),
    ):
        return CloudTasksAuthenticationError(
            f"Cloud Tasks authentication failed while attempting to {operation}."
        )
    if isinstance(error, (*_TRANSIENT_GOOGLE_ERRORS, google_exceptions.RetryError)):
        return CloudTasksTransientError(
            f"Cloud Tasks remained unavailable while attempting to {operation}."
        )
    if isinstance(error, google_exceptions.GoogleAPICallError):
        return CloudTasksRequestError(
            f"Cloud Tasks rejected the request while attempting to {operation}."
        )
    raise error
