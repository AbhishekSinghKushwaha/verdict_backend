"""Schemas for the hybrid retrieval surface.

A search response carries provenance on purpose: `rrf_score` says how many
retrieval legs agreed on a clause, `rerank_score` says what the cross-encoder
made of it. Legal users do not trust a black-box ranking, and neither should
anyone debugging one.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import RERANK_TOP_N, ClauseType


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=RERANK_TOP_N, ge=1, le=50)
    include_graph: bool = True


class ClauseMatch(BaseModel):
    """A fused-and-reranked clause hit."""
    model_config = ConfigDict(extra="allow")

    id: str
    contract_id: str | None = None
    clause_type: ClauseType = ClauseType.GENERAL
    text: str
    page_num: int | None = None

    score: float | None = None           # raw similarity from the vector leg
    rrf_score: float | None = None       # cross-leg agreement
    rerank_score: float | None = None    # Cohere cross-encoder, final ordering


class GraphHit(BaseModel):
    """One row from the NL->Cypher leg. Column names vary per generated
    query, so the row is kept open rather than pinned to a schema."""
    model_config = ConfigDict(extra="allow")


class SearchResponse(BaseModel):
    clause_matches: list[ClauseMatch] = Field(default_factory=list)
    graph_results: list[dict] = Field(default_factory=list)


class GraphQueryRequest(BaseModel):
    """Natural-language question routed straight at the knowledge graph,
    bypassing vector retrieval."""
    query: str = Field(min_length=1, max_length=1000)
