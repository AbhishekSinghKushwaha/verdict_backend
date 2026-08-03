"""FastAPI application entrypoint.

    uvicorn app.main:app --reload

Startup is deliberately cheap: the Neo4j driver, Redis clients, Supabase
client and the compiled agent are all lazily constructed on first use. The
one thing done eagerly is the graph schema, because the uniqueness constraint
on Obligation.id is what makes re-running the agent idempotent, and it has to
exist before the first write.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agents.graph import close_agent
from app.api import contracts, graph, obligations, search, stream
from app.core.config import get_settings
from app.db.neo4j import close_neo4j
from app.db.redis import close_redis
from app.graph.client import ensure_schema

logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await ensure_schema()
    except Exception as e:
        # A cold Aura instance takes ~30s to wake. Failing startup over that
        # would take the whole API down for a dependency only the graph
        # endpoints need; the constraints get created on the next boot.
        logger.warning("Neo4j schema setup skipped: %s", e)

    yield

    # Reverse order of acquisition. All three were previously leaked on
    # shutdown except the Neo4j driver.
    await close_agent()
    await close_redis()
    await close_neo4j()


app = FastAPI(title="VERDICT API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "https://your-app.vercel.app",   # update after Vercel deploy
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(contracts.router, prefix="/contracts", tags=["contracts"])
app.include_router(obligations.router, prefix="/obligations", tags=["obligations"])
app.include_router(search.router, prefix="/search", tags=["search"])
app.include_router(graph.router, prefix="/graph", tags=["graph"])
app.include_router(stream.router, tags=["stream"])


@app.get("/health")
async def health():
    return {"status": "ok", "version": "1.0.0", "env": settings.app_env}
