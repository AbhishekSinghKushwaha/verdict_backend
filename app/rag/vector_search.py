"""Dense retrieval leg — pgvector cosine search via the
`search_clauses_vector` RPC.

The lexical leg moved out to `app.rag.bm25_search`; this module is dense-only
now. Keeping both here meant callers imported "vector_search" to get a BM25
function, which is exactly the import nobody expects to find.
"""

from postgrest.exceptions import APIError

from app.core.constants import RPC_VECTOR_SEARCH, VECTOR_TOP_K
from app.db.supabase import get_supabase


def vector_search(
    embedding: list[float], org_id: str, k: int = VECTOR_TOP_K
) -> list[dict]:
    """Return up to `k` semantically similar clauses for the org.

    Degrades to an empty list rather than raising, for the same reason the
    lexical leg does: hybrid search should survive one leg going down.
    """
    if not embedding:
        return []
    try:
        res = get_supabase().rpc(RPC_VECTOR_SEARCH, {
            "query_embedding": embedding,
            "p_org_id": org_id,
            "match_count": k,
        }).execute()
        return res.data or []
    except APIError:
        return []
