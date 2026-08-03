"""Redis connection management and the ingestion progress channel.

Two clients, because the two callers are different worlds: Celery tasks are
synchronous, FastAPI's SSE endpoint is not. Both are process-level singletons
— Upstash's free tier caps concurrent connections, and the previous code
opened a fresh connection on every single progress publish.
"""

import json
from typing import AsyncIterator

import redis as redis_sync
import redis.asyncio as redis_async

from app.core.config import get_settings
from app.core.constants import ContractStatus, progress_channel

_sync_client: redis_sync.Redis | None = None
_async_client: redis_async.Redis | None = None

# Upstash drops idle connections; keepalive plus a health check on checkout
# turns a stale socket into a transparent reconnect instead of a 500.
_CONNECT_KWARGS = dict(
    decode_responses=True,
    socket_keepalive=True,
    socket_connect_timeout=5,
    health_check_interval=30,
    retry_on_timeout=True,
)


def get_redis() -> redis_sync.Redis:
    """Blocking client, for Celery workers."""
    global _sync_client
    if _sync_client is None:
        _sync_client = redis_sync.from_url(get_settings().redis_url, **_CONNECT_KWARGS)
    return _sync_client


def get_async_redis() -> redis_async.Redis:
    """Async client, for FastAPI request handlers and SSE streams."""
    global _async_client
    if _async_client is None:
        _async_client = redis_async.from_url(get_settings().redis_url, **_CONNECT_KWARGS)
    return _async_client


async def close_redis() -> None:
    """Called from the FastAPI lifespan shutdown hook."""
    global _async_client
    if _async_client is not None:
        await _async_client.aclose()
        _async_client = None


# --------------------------------------------------------------------------
# Ingestion progress channel
# --------------------------------------------------------------------------

def publish_progress(contract_id: str, stage: str, detail: str = "") -> None:
    """Fire-and-forget from the worker. Progress reporting must never be the
    thing that fails an otherwise successful ingestion, so this swallows
    connection errors rather than propagating them."""
    try:
        get_redis().publish(
            progress_channel(contract_id),
            json.dumps({"stage": str(stage), "detail": detail}),
        )
    except redis_sync.RedisError:
        pass


async def subscribe_progress(contract_id: str) -> AsyncIterator[dict]:
    """Yield progress frames for one contract until it reaches a terminal
    status. Caller is responsible for wrapping this in a timeout — a worker
    that dies mid-parse will never publish a terminal frame."""
    client = get_async_redis()
    pubsub = client.pubsub()
    await pubsub.subscribe(progress_channel(contract_id))
    try:
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            try:
                frame = json.loads(message["data"])
            except (ValueError, TypeError):
                continue
            yield frame
            if frame.get("stage") in (ContractStatus.INDEXED, ContractStatus.FAILED):
                break
    finally:
        await pubsub.unsubscribe(progress_channel(contract_id))
        await pubsub.aclose()
