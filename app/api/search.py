from fastapi import APIRouter, Depends

from app.core.auth import AuthContext, get_auth
from app.models.search import SearchRequest, SearchResponse
from app.rag.search import hybrid_search

router = APIRouter()


@router.post("", response_model=SearchResponse)
async def search(body: SearchRequest, auth: AuthContext = Depends(get_auth)):
    """Hybrid retrieval across the org's clause corpus and knowledge graph.

    The request model moved to `app.models.search` so a client generated
    from the OpenAPI schema picks up the bounds on `query` and `top_k`
    instead of discovering them at runtime.
    """
    return await hybrid_search(body.query, auth.org_id, top_k=body.top_k)
