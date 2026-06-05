"""Routing-model selector execution."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
from time import monotonic
from typing import Protocol

from app.core.model_registry import ResolvedModel, resolve_public_model
from app.core.pi_executor import PiExecutionRequest
from app.core.routing_models import VirtualRoutingModel
from app.schemas.routing import (
    NormalizedMessage,
    NormalizedRoutingRequest,
    RoutingSelectionMetadata,
)


class RoutingSelectorExecutor(Protocol):
    """Executor interface used for routing selector calls."""

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        """Return a final Pi assistant message."""


@dataclass(frozen=True, slots=True)
class RoutingSelection:
    """Resolved selector result."""

    selected_model: ResolvedModel
    metadata: RoutingSelectionMetadata


class RoutingSelectorError(ValueError):
    """Raised when a routing selector cannot produce a valid route."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "routing_selector_failed",
        param: str | None = "routing",
        status_code: int = 502,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.param = param
        self.status_code = status_code


class RoutingSelector:
    """Ask a Dari-owned selector model to rank compatible candidates."""

    def __init__(
        self,
        *,
        executor: RoutingSelectorExecutor,
        selector_provider_api_key: str | None,
    ) -> None:
        self._executor = executor
        self._selector_provider_api_key = selector_provider_api_key

    async def select(
        self,
        request: NormalizedRoutingRequest,
        *,
        virtual_model: VirtualRoutingModel,
        candidates: Sequence[ResolvedModel],
    ) -> RoutingSelection:
        """Return the selected model and normalized ranking metadata."""
        if not self._selector_provider_api_key:
            raise RoutingSelectorError(
                "Dari routing selector credentials are not configured.",
                code="routing_selector_not_configured",
                status_code=501,
            )

        selector_model = resolve_public_model(
            virtual_model.selector_model,
            param="model",
        )
        selector_request = _selector_request(
            request,
            selector_model_id=selector_model.public_id,
            candidates=candidates,
        )
        started_at = monotonic()
        message = await self._executor.complete(
            PiExecutionRequest(
                request=selector_request,
                selected_model=selector_model,
                provider_api_key=self._selector_provider_api_key,
            )
        )
        if message.get("stopReason") in {"error", "aborted"}:
            raise RoutingSelectorError("Routing selector execution failed.")
        ranked_models = _normalized_ranking(
            message,
            [candidate.public_id for candidate in candidates],
        )
        selected_model = _candidate_by_id(candidates, ranked_models[0])
        return RoutingSelection(
            selected_model=selected_model,
            metadata=RoutingSelectionMetadata(
                virtual_model=virtual_model.public_id,
                selector_model=selector_model.public_id,
                requested_candidates=request.routing.candidate_models,
                effective_candidates=tuple(
                    candidate.public_id for candidate in candidates
                ),
                ranked_models=tuple(ranked_models),
                selected_model=selected_model.public_id,
                selector_message=message,
                selector_started_at=started_at,
            ),
        )


def _selector_request(
    request: NormalizedRoutingRequest,
    *,
    selector_model_id: str,
    candidates: Sequence[ResolvedModel],
) -> NormalizedRoutingRequest:
    return NormalizedRoutingRequest(
        request_id=f"{request.request_id}:routing",
        requested_model=selector_model_id,
        messages=(
            NormalizedMessage(
                role="system",
                content=_system_prompt(),
            ),
            NormalizedMessage(
                role="user",
                content=_user_prompt(request, candidates),
            ),
        ),
        response_mode="buffered",
        temperature=0,
        max_tokens=512,
        response_format=_response_format(candidates),
        metadata={
            **(request.metadata or {}),
            "request_id": request.request_id,
            "purpose": "routing_selection",
            "virtual_model": request.requested_model,
        },
        user=request.user,
    )


def _system_prompt() -> str:
    return "\n".join(
        [
            "You are a model routing selector.",
            "",
            "Rank the available models from most appropriate to least appropriate for the user's request.",
            "You must only use model IDs from the available models list.",
            "Return valid JSON only.",
            "",
            "Rules:",
            "- Include each available model at most once.",
            "- The first model is the model the router will execute.",
            "- Do not invent model IDs.",
            "- Do not include explanations.",
        ]
    )


def _user_prompt(
    request: NormalizedRoutingRequest,
    candidates: Sequence[ResolvedModel],
) -> str:
    sections: list[str] = []
    if request.routing.instructions:
        sections.extend(
            [
                "<routing_instructions>",
                request.routing.instructions,
                "</routing_instructions>",
                "",
            ]
        )
    sections.extend(
        [
            "<recent_conversation>",
            _recent_conversation(request.messages),
            "</recent_conversation>",
            "",
            "<available_models>",
            "\n".join(candidate.public_id for candidate in candidates),
            "</available_models>",
        ]
    )
    return "\n".join(sections)


def _recent_conversation(messages: Sequence[NormalizedMessage]) -> str:
    current_user_index = _last_role_index(messages, "user", before_index=len(messages))
    if current_user_index is None:
        raise RoutingSelectorError(
            "Routing requests require a current user message.",
            code="invalid_routing_request",
            param="messages",
            status_code=400,
        )

    previous_user_index = _last_role_index(
        messages,
        "user",
        before_index=current_user_index,
    )
    if previous_user_index is None:
        return _conversation_line(messages[current_user_index])

    assistant_index = _first_role_index(
        messages,
        "assistant",
        after_index=previous_user_index,
        before_index=current_user_index,
    )
    if assistant_index is None:
        return _conversation_line(messages[current_user_index])

    return "\n".join(
        [
            _conversation_line(messages[previous_user_index]),
            _conversation_line(messages[assistant_index]),
            _conversation_line(messages[current_user_index]),
        ]
    )


def _last_role_index(
    messages: Sequence[NormalizedMessage],
    role: str,
    *,
    before_index: int,
) -> int | None:
    for index in range(before_index - 1, -1, -1):
        if messages[index].role == role:
            return index
    return None


def _first_role_index(
    messages: Sequence[NormalizedMessage],
    role: str,
    *,
    after_index: int,
    before_index: int,
) -> int | None:
    for index in range(after_index + 1, before_index):
        if messages[index].role == role:
            return index
    return None


def _conversation_line(message: NormalizedMessage) -> str:
    return f"{message.role}: {_message_text(message)}"


def _message_text(message: NormalizedMessage) -> str:
    content = message.content
    if content is None:
        return ""
    if isinstance(content, str):
        return content

    text_parts: list[str] = []
    for part in content:
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            text_parts.append(str(part["text"]))
    return "\n".join(text_parts)


def _response_format(candidates: Sequence[ResolvedModel]) -> dict[str, object]:
    candidate_ids = [candidate.public_id for candidate in candidates]
    return {
        "type": "json_schema",
        "jsonSchema": {
            "name": "dari_routing_selection",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "ranked_models": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": candidate_ids,
                        },
                        "minItems": 1,
                        "maxItems": len(candidate_ids),
                    }
                },
                "required": ["ranked_models"],
            },
        },
    }


def _normalized_ranking(
    message: dict[str, object],
    candidate_ids: list[str],
) -> list[str]:
    payload = _selector_payload(message)
    ranked_models = payload.get("ranked_models")
    if not isinstance(ranked_models, list):
        raise RoutingSelectorError(
            "Routing selector output must include `ranked_models`.",
            code="routing_selector_invalid_output",
        )

    candidate_set = set(candidate_ids)
    ranking: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(ranked_models):
        if not isinstance(item, str):
            raise RoutingSelectorError(
                f"`ranked_models[{index}]` must be a model slug string.",
                code="routing_selector_invalid_output",
            )
        if item not in candidate_set:
            raise RoutingSelectorError(
                f"Routing selector returned `{item}`, which is not an effective candidate.",
                code="routing_selector_invalid_choice",
            )
        if item not in seen:
            ranking.append(item)
            seen.add(item)

    for candidate_id in candidate_ids:
        if candidate_id not in seen:
            ranking.append(candidate_id)
    if not ranking:
        raise RoutingSelectorError(
            "Routing selector returned no usable model ranking.",
            code="routing_selector_invalid_output",
        )
    return ranking


def _selector_payload(message: dict[str, object]) -> dict[str, object]:
    text = _assistant_text(message)
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RoutingSelectorError(
            "Routing selector returned invalid JSON.",
            code="routing_selector_invalid_output",
        ) from exc
    if not isinstance(decoded, dict):
        raise RoutingSelectorError(
            "Routing selector JSON output must be an object.",
            code="routing_selector_invalid_output",
        )
    return decoded


def _assistant_text(message: dict[str, object]) -> str:
    content = message.get("content")
    if not isinstance(content, list):
        raise RoutingSelectorError(
            "Routing selector response missing assistant content.",
            code="routing_selector_invalid_output",
        )
    text_parts: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str):
                text_parts.append(text)
    return "".join(text_parts).strip()


def _candidate_by_id(
    candidates: Sequence[ResolvedModel],
    public_id: str,
) -> ResolvedModel:
    for candidate in candidates:
        if candidate.public_id == public_id:
            return candidate
    raise RoutingSelectorError(
        f"Routing selector chose unavailable model `{public_id}`.",
        code="routing_selector_invalid_choice",
    )
