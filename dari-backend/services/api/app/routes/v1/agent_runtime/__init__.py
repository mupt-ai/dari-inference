"""Hosted-agent deployment/session API boundary.

The modules in this package are the compatibility surface for Dari-hosted
Flue agents: source snapshots, publishing, sessions, messages, files, storage
bindings, and session batches. Keep them grouped here so router/platform routes
can evolve without accidentally depending on the hosted-agent runtime path.

Public URLs intentionally remain under /v1 for backwards compatibility.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.v1.agent_runtime.agents.user_views import router as agents_user_router
from app.routes.v1.agent_runtime.agents.views import router as agents_router
from app.routes.v1.agent_runtime.files.views import router as files_router
from app.routes.v1.agent_runtime.messages.views import router as messages_router
from app.routes.v1.agent_runtime.session_batches.views import (
    router as session_batches_router,
)
from app.routes.v1.agent_runtime.sessions.views import router as sessions_router
from app.routes.v1.agent_runtime.source_snapshots.views import (
    router as source_snapshots_router,
)
from app.routes.v1.agent_runtime.storage_bindings.views import (
    router as storage_bindings_router,
)

router = APIRouter()
router.include_router(storage_bindings_router)
router.include_router(agents_router)
router.include_router(agents_user_router)
router.include_router(source_snapshots_router)
router.include_router(session_batches_router)
router.include_router(sessions_router)
router.include_router(messages_router)
router.include_router(files_router)
