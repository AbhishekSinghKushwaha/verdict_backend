"""Final ranking stage — Cohere cross-encoder rerank.

Everything upstream is a bi-encoder or a lexical index: the query and the
document are scored apart and compared by distance. A cross-encoder reads
both together, so it can tell "Licensee shall indemnify Licensor" from
"Licensor shall indemnify Licensee" — a distinction cosine similarity is
almost blind to and one that inverts the legal meaning.

It runs last because it is the expensive stage. Twenty fused candidates in,
five out.
"""

import cohere

from app.core.constants import RERANK_MODEL, RERANK_TOP_N
from app.core.config import get_settings

_client: cohere.AsyncClient | None = None


def get_client() -> cohere.AsyncClient:
    """Lazily constructed so importing this module does not require a live
    Cohere key — tests and the ingestion worker never rerank anything."""
    global _client
    if _client is None:
        _client = cohere.AsyncClient(get_settings().cohere_api_key)
    return _client


async def rerank(
    query: str,
    documents: list[dict],
    top_n: int = RERANK_TOP_N,
    text_key: str = "text",
) -> list[dict]:
    """Re-order `documents` by cross-encoder relevance to `query`.

    Returns the same dicts with a `rerank_score` added. On any API failure it
    falls back to the incoming order truncated to `top_n`: the fused RRF
    ranking is already decent, and a rerank outage should degrade result
    quality, not turn search into a 500.
    """
    if not documents:
        return []

    texts = [str(d.get(text_key) or "") for d in documents]
    try:
        response = await get_client().rerank(
            model=RERANK_MODEL,
            query=query,
            documents=texts,
            top_n=min(top_n, len(texts)),
        )
    except Exception:
        return [{**d, "rerank_score": None} for d in documents[:top_n]]

    return [
        {**documents[r.index], "rerank_score": r.relevance_score}
        for r in response.results
        if 0 <= r.index < len(documents)
    ]
