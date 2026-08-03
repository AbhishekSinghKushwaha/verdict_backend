"""Lexical retrieval leg — Postgres full-text ranking via the
`search_clauses_bm25` RPC.

This leg exists because embeddings are bad at exactly the things legal search
depends on: a defined term like "Change of Control", a dollar figure, a
section number, a party name. A bi-encoder maps those to a neighbourhood of
"vaguely contractual"; ts_rank matches the literal token. Fusion in
`app.rag.fusion` is what lets the two disagree productively.
"""

import re

from postgrest.exceptions import APIError

from app.core.constants import BM25_TOP_K, RPC_BM25_SEARCH
from app.db.supabase import get_supabase

# tsquery operators would otherwise be parsed as syntax by the RPC.
_TSQUERY_SPECIALS = re.compile(r"[&|!():*<>\\]")
_MAX_QUERY_CHARS = 500


def normalize_query(query: str) -> str:
    """Strip characters Postgres would read as tsquery operators.

    The RPC is expected to wrap this in `websearch_to_tsquery`, which is
    forgiving, but an unbalanced paren still raises rather than returning
    nothing — and a lexical leg that raises takes the whole hybrid search
    down with it.
    """
    cleaned = _TSQUERY_SPECIALS.sub(" ", query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:_MAX_QUERY_CHARS]


def bm25_search(query: str, org_id: str, k: int = BM25_TOP_K) -> list[dict]:
    """Return up to `k` lexically-ranked clauses for the org.

    Degrades to an empty list rather than raising: a hybrid search with three
    healthy legs and one dead one should still answer.
    """
    normalized = normalize_query(query)
    if not normalized:
        return []
    try:
        res = get_supabase().rpc(RPC_BM25_SEARCH, {
            "query_text": normalized,
            "p_org_id": org_id,
            "match_count": k,
        }).execute()
        return res.data or []
    except APIError:
        return []
