"""Hybrid retrieval orchestration.

Four legs, fused, then reranked:

    plain vector ─┐
    HyDE vector  ─┼─> RRF fusion ─> Cohere cross-encoder ─> top N
    BM25         ─┘
    graph (NL->Cypher) ───────────────> returned alongside

The graph leg is deliberately *not* fused with the other three. It answers a
different shape of question — "which parties appear in more than one
indemnification" is not a clause you can rank against clauses — so it comes
back as its own result set rather than flattened into the ranking.
"""

import asyncio

from app.core.constants import RERANK_TOP_N
from app.ingestion.embedder import embed_query
from app.rag.bm25_search import bm25_search
from app.rag.fusion import rrf_fuse
from app.rag.graph_rag import graph_search
from app.rag.hyde import hyde_enhanced_embedding
from app.rag.reranker import rerank
from app.rag.vector_search import vector_search


def _blocking_legs(query: str, org_id: str) -> tuple[list[dict], list[dict]]:
    """The two synchronous Supabase legs, run together off the event loop.

    These are blocking network calls (and `embed_query` is blocking CPU work
    on top). Left inline in the coroutine they stall the loop for the
    duration, which under concurrent search traffic serialises every request
    the process is handling — including the SSE streams.
    """
    return vector_search(embed_query(query), org_id), bm25_search(query, org_id)


async def hybrid_search(query: str, org_id: str, top_k: int = RERANK_TOP_N) -> dict:
    # The two LLM-backed legs and the two Postgres legs all start together.
    plain_and_bm25 = asyncio.to_thread(_blocking_legs, query, org_id)
    hyde_task = hyde_enhanced_embedding(query)
    graph_task = graph_search(query, org_id)

    (plain_results, bm25_results), hyde_vec, graph_results = await asyncio.gather(
        plain_and_bm25, hyde_task, graph_task
    )

    # Depends on the HyDE result, so it cannot join the gather above.
    hyde_results = await asyncio.to_thread(vector_search, hyde_vec, org_id)

    fused = rrf_fuse([plain_results, hyde_results, bm25_results])
    top = await rerank(query, fused, top_n=top_k)

    return {"clause_matches": top, "graph_results": graph_results}
