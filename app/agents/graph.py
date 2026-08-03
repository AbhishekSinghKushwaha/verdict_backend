"""Compiled agent, with Redis-backed checkpointing.

Topology lives in `app.agents.dag`; this module only handles compilation and
the checkpointer's lifecycle.

Two things were wrong with the previous construction, both silently:

- `RedisSaver.from_conn_string()` is a context manager (it *yields* the
  saver), so assigning its return value handed `compile()` a
  `_GeneratorContextManager` instead of a checkpointer.
- `RedisSaver` is the *synchronous* saver. The runner drives the agent with
  `astream`, which needs `AsyncRedisSaver`; the sync one raises as soon as
  LangGraph tries to await a checkpoint write.

`asetup()` also has to run once before first use — it creates the RediSearch
indices the saver queries. It is idempotent, so doing it lazily on first
access is safe and keeps module import free of I/O.
"""

import asyncio
from typing import Any

from langgraph.checkpoint.redis.aio import AsyncRedisSaver

from app.agents.dag import build_dag
from app.core.config import get_settings

_agent: Any | None = None
_checkpointer: AsyncRedisSaver | None = None
_lock = asyncio.Lock()


async def get_contract_agent() -> Any:
    """Process-wide singleton compiled agent.

    The lock plus the repeated None check is the double-checked pattern:
    without it two SSE streams opening at once would each build a saver and
    race on `asetup()`.
    """
    global _agent, _checkpointer
    if _agent is not None:
        return _agent
    async with _lock:
        if _agent is None:
            _checkpointer = AsyncRedisSaver(get_settings().redis_url)
            await _checkpointer.asetup()
            _agent = build_dag().compile(checkpointer=_checkpointer)
    return _agent


async def close_agent() -> None:
    """Release the checkpointer's Redis connection. Called from the FastAPI
    lifespan shutdown hook."""
    global _agent, _checkpointer
    if _checkpointer is not None:
        client = getattr(_checkpointer, "_redis", None)
        if client is not None and hasattr(client, "aclose"):
            await client.aclose()
    _agent, _checkpointer = None, None
