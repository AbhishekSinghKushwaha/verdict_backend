"""Request/response schemas for the contract surface.

These describe what crosses the HTTP boundary, not what Postgres stores.
`extra="ignore"` on the read models is deliberate: Supabase returns whatever
columns `select("*")` happens to include, and a new column should never 500
the API.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import ClauseType, ContractStatus


class ContractMetadata(BaseModel):
    """The JSONB `contracts.metadata` blob, written across two stages: the
    upload handler seeds file_size, the ingestion worker fills the rest."""
    model_config = ConfigDict(extra="allow")

    title: str | None = None
    file_size: int | None = None
    char_count: int | None = None
    clause_count: int | None = None


class ContractSummary(BaseModel):
    """Row shape for `GET /contracts` — deliberately narrow, the list view
    never needs clause text."""
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    status: ContractStatus
    metadata: ContractMetadata = Field(default_factory=ContractMetadata)
    created_at: datetime | None = None


class ClauseOut(BaseModel):
    """A chunk as stored in `clauses`. The 384-dim embedding is never
    serialised outward — it is ~6KB of noise per row to any client."""
    model_config = ConfigDict(extra="ignore")

    id: str
    contract_id: str | None = None
    clause_type: ClauseType = ClauseType.GENERAL
    text: str
    page_num: int | None = None


class ContractDetail(ContractSummary):
    """`GET /contracts/{id}` — summary plus everything the detail page needs
    in one round trip."""
    file_path: str | None = None
    error_message: str | None = None
    updated_at: datetime | None = None
    obligations: list[dict] = Field(default_factory=list)


class UploadResponse(BaseModel):
    """Returned the instant the file lands in storage. Ingestion continues
    asynchronously; the client follows it on the SSE progress stream."""
    contract_id: str
    status: ContractStatus = ContractStatus.PENDING


class IngestProgress(BaseModel):
    """One frame on the `progress:{contract_id}` Redis channel."""
    stage: ContractStatus
    detail: str = ""


# --------------------------------------------------------------------------
# Graph projection
# --------------------------------------------------------------------------
# The network payload hangs off a contract (`/contracts/{id}/network`) and is
# also served standalone by the graph router, so it lives with the contract
# models rather than being duplicated in both.

class GraphNode(BaseModel):
    id: str
    label: str                       # primary Neo4j label: Contract|Obligation|Party
    props: dict = Field(default_factory=dict)


class GraphEdge(BaseModel):
    source: str
    target: str
    type: str                        # HAS_OBLIGATION|BINDS|OWED_TO


class ContractNetwork(BaseModel):
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
