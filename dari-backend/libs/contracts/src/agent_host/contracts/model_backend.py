"""Agent model-backend runtime metadata helpers."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal

AGENT_HOST_METADATA_KEY = "agent_host"
MODEL_BACKEND_METADATA_KEY = "model_backend"
MODEL_BACKEND_KIND_DIRECT = "direct"
MODEL_BACKEND_KIND_ROUTER = "router"
MANIFEST_MODEL_BACKEND_FIELDS = frozenset({"kind", "router_id"})
ROUTER_LLM_MODEL = "dari/routing"
ROUTER_LLM_PROVIDER = "openrouter"
ROUTER_ORGANIZATION_HEADER = "X-Dari-Organization-Id"
ROUTING_INTERNAL_TOKEN_CREDENTIAL_NAME = "DARI_ROUTING_INTERNAL_TOKEN"


@dataclass(frozen=True, slots=True)
class AgentModelBackend:
    """Normalized model backend selection for an agent version."""

    kind: Literal["direct", "router"]
    router_id: str | None = None


def direct_model_backend() -> AgentModelBackend:
    return AgentModelBackend(kind=MODEL_BACKEND_KIND_DIRECT)


def router_model_backend(router_id: str) -> AgentModelBackend:
    normalized = router_id.strip()
    if not normalized:
        raise ValueError("router_id must be non-empty for router model backends.")
    return AgentModelBackend(kind=MODEL_BACKEND_KIND_ROUTER, router_id=normalized)


def manifest_model_backend_from_object(value: object) -> AgentModelBackend | None:
    """Read the optional model-backend selection from a manifest object."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("Manifest model_backend must be a mapping.")
    unsupported = sorted(
        (key for key in value if key not in MANIFEST_MODEL_BACKEND_FIELDS), key=str
    )
    if unsupported:
        quoted = ", ".join(repr(key) for key in unsupported)
        raise ValueError(
            f"Manifest model_backend contains unsupported fields: {quoted}."
        )

    kind = value.get("kind")
    router_id = value.get("router_id")
    if kind is None:
        if router_id is None:
            raise ValueError("Manifest model_backend must set router_id.")
        kind = MODEL_BACKEND_KIND_ROUTER

    if kind == MODEL_BACKEND_KIND_DIRECT:
        if router_id is not None:
            raise ValueError(
                "Manifest model_backend.router_id is only valid when kind is 'router'."
            )
        return direct_model_backend()
    if kind == MODEL_BACKEND_KIND_ROUTER:
        if not isinstance(router_id, str) or not router_id.strip():
            raise ValueError(
                "Manifest model_backend.router_id must be a non-empty string."
            )
        return router_model_backend(router_id)
    raise ValueError("Manifest model_backend.kind must be 'direct' or 'router'.")


def read_model_backend(runtime_metadata: object) -> AgentModelBackend:
    """Read the agent model-backend selection from runtime metadata."""
    if not isinstance(runtime_metadata, dict):
        return direct_model_backend()
    agent_host = runtime_metadata.get(AGENT_HOST_METADATA_KEY)
    if not isinstance(agent_host, dict):
        return direct_model_backend()
    raw_backend = agent_host.get(MODEL_BACKEND_METADATA_KEY)
    if not isinstance(raw_backend, dict):
        return direct_model_backend()
    kind = raw_backend.get("kind")
    if kind == MODEL_BACKEND_KIND_DIRECT:
        return direct_model_backend()
    if kind == MODEL_BACKEND_KIND_ROUTER:
        router_id = raw_backend.get("router_id")
        if not isinstance(router_id, str) or not router_id.strip():
            raise ValueError("agent_host.model_backend.router_id must be non-empty.")
        return router_model_backend(router_id)
    if kind is None:
        return direct_model_backend()
    raise ValueError("agent_host.model_backend.kind must be 'direct' or 'router'.")


def write_model_backend(
    runtime_metadata: dict[str, Any] | None,
    backend: AgentModelBackend,
    *,
    include_direct: bool = False,
) -> dict[str, Any]:
    """Return runtime metadata with the model-backend selection applied.

    Direct is the default when no model_backend metadata is present. Set
    ``include_direct`` when callers need an explicit direct selection that should
    take precedence over a manifest ``model_backend`` block.
    """
    merged: dict[str, Any] = (
        {} if runtime_metadata is None else deepcopy(runtime_metadata)
    )
    agent_host = merged.get(AGENT_HOST_METADATA_KEY)
    if not isinstance(agent_host, dict):
        agent_host = {}
        merged[AGENT_HOST_METADATA_KEY] = agent_host

    if backend.kind == MODEL_BACKEND_KIND_DIRECT:
        if include_direct:
            agent_host[MODEL_BACKEND_METADATA_KEY] = {"kind": MODEL_BACKEND_KIND_DIRECT}
        else:
            agent_host.pop(MODEL_BACKEND_METADATA_KEY, None)
        return merged
    if backend.kind != MODEL_BACKEND_KIND_ROUTER or backend.router_id is None:
        raise ValueError("router model backends require router_id.")

    agent_host[MODEL_BACKEND_METADATA_KEY] = {
        "kind": MODEL_BACKEND_KIND_ROUTER,
        "router_id": backend.router_id,
    }
    return merged


def model_backend_to_dict(backend: AgentModelBackend) -> dict[str, str]:
    if backend.kind == MODEL_BACKEND_KIND_DIRECT:
        return {"kind": MODEL_BACKEND_KIND_DIRECT}
    if backend.router_id is None:
        raise ValueError("router model backends require router_id.")
    return {"kind": MODEL_BACKEND_KIND_ROUTER, "router_id": backend.router_id}
