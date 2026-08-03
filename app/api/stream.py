"""Server-sent event streams.

Two of them, for two different long-running things:

- `/contracts/{id}/ingest/stream` follows the Celery ingestion worker, which
  reports over Redis pub/sub.
- `/contracts/{id}/analyze/stream` follows the LangGraph agent, which yields
  its reasoning trace directly.

SSE rather than WebSockets: the traffic is one-directional and SSE survives
Render's proxy without an upgrade handshake.
"""

import asyncio
import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.agents.runner import run_agent_with_stream
from app.core.auth import AuthContext, get_auth
from app.db.redis import subscribe_progress
from app.db.supabase import get_supabase

router = APIRouter()

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",   # disables proxy buffering on Render
    "Connection": "keep-alive",
}

# Idle timeout, not total: a worker that dies mid-parse never publishes a
# terminal frame, and the subscriber would otherwise wait on it forever.
# Generous, because marker-pdf on a long contract genuinely goes quiet for
# minutes at a time.
INGEST_IDLE_TIMEOUT = 600


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _owns(contract_id: str, org_id: str) -> bool:
    res = (
        get_supabase().table("contracts").select("id")
        .eq("id", contract_id).eq("org_id", org_id)
        .limit(1).execute()
    )
    return bool(res.data)


@router.get("/contracts/{contract_id}/ingest/stream")
async def ingest_stream(contract_id: str, auth: AuthContext = Depends(get_auth)):
    """Live parsing/embedding progress for an upload.

    The worker has published these frames since the first commit; nothing was
    ever subscribed to them, so the upload UI had no way to show anything
    between "pending" and "done".
    """
    async def event_generator():
        if not _owns(contract_id, auth.org_id):
            yield _sse({"error": "Contract not found"})
            return

        frames = subscribe_progress(contract_id)
        try:
            while True:
                # Manual iteration so the timeout applies per frame.
                # `asyncio.timeout` would be cleaner but is 3.11+, and this
                # project runs on 3.10.
                try:
                    frame = await asyncio.wait_for(
                        frames.__anext__(), timeout=INGEST_IDLE_TIMEOUT
                    )
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    yield _sse({"error": "Ingestion went quiet; giving up"})
                    break
                yield _sse(frame)
        except Exception as e:
            yield _sse({"error": str(e)})
        finally:
            await frames.aclose()
        yield _sse({"done": True})

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=SSE_HEADERS
    )


@router.get("/contracts/{contract_id}/analyze/stream")
async def analyze_stream(contract_id: str, auth: AuthContext = Depends(get_auth)):
    """Live reasoning trace from the multi-agent analysis run."""
    async def event_generator():
        count = 0
        try:
            async for trace_line in run_agent_with_stream(contract_id, auth.org_id):
                count += 1
                yield _sse({"trace": trace_line})
                await asyncio.sleep(0.05)   # let the frontend paint each line
            yield _sse({"done": True, "events": count})
        except Exception as e:
            yield _sse({"error": str(e)})

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=SSE_HEADERS
    )
