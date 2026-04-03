"""Public message routes, including async, sync, and SSE surfaces."""

from fastapi import APIRouter

router = APIRouter(tags=["messages"])
