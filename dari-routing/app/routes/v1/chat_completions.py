"""OpenAI-compatible chat completions routes."""

from __future__ import annotations

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.adapters.ingress_openai_chat import normalize_chat_completion_request
from app.core.errors import RouteSelectionError, UnsupportedRequestFieldError
from app.core.field_policy import validate_chat_completion_fields
from app.core.route_selector import select_route
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.openai_errors import build_error_response

router = APIRouter(tags=["chat"])


@router.post("/chat/completions")
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
) -> JSONResponse:
    """Validate an OpenAI-compatible request before Pi execution is wired."""
    request_id = getattr(request.state, "request_id", None)
    try:
        validate_chat_completion_fields(payload)
    except UnsupportedRequestFieldError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=build_error_response(
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.field,
                code="unsupported_field",
            ),
        )

    normalized_request = normalize_chat_completion_request(
        payload,
        request_id=request_id or "",
    )
    try:
        route_decision = select_route(normalized_request)
    except RouteSelectionError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=build_error_response(
                message=exc.message,
                error_type="invalid_request_error",
                param="routing.candidate_models",
                code="invalid_routing_request",
            ),
        )
    return JSONResponse(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        content=build_error_response(
            message=(
                "Pi-AI execution is not wired yet. The routing scaffold currently "
                f"validates request shape and selected route `{route_decision.kind}` only."
            ),
            error_type="server_error",
            param=None,
            code="execution_not_configured",
            request_id=request_id,
        ),
    )
