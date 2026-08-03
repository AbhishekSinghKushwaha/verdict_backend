"""Knowledge-graph endpoints: portfolio analytics and natural-language query.

Everything here is read-only and goes through `app.graph.client.run_read`,
which refuses any Cypher containing a write clause. That matters most for
`POST /graph/query`, where the Cypher is model-generated.

Every query is parameterised on `org_id`. Party nodes carry the tenancy key,
so cross-tenant isolation in the graph is a `WHERE p.org_id = $org_id`, not
an assumption about who is calling.
"""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.auth import AuthContext, get_auth
from app.core.constants import RENEWAL_LOOKAHEAD_DAYS, RISK_HIGH_THRESHOLD
from app.db.supabase import get_supabase
from app.graph import queries
from app.graph.client import UnsafeCypherError, fetch_network, run_read
from app.models.contracts import ContractNetwork
from app.models.search import GraphQueryRequest
from app.rag.graph_rag import graph_search

router = APIRouter()


def _assert_owns_contract(contract_id: str, org_id: str) -> None:
    """Neo4j Contract nodes do not carry org_id — the graph is written with
    tenancy on Party only. Postgres is the authority on ownership, so check
    there before projecting anything out of the graph."""
    res = (
        get_supabase().table("contracts").select("id")
        .eq("id", contract_id).eq("org_id", org_id)
        .limit(1).execute()
    )
    if not res.data:
        raise HTTPException(404, "Contract not found")


@router.get("/network/{contract_id}", response_model=ContractNetwork)
async def contract_network(contract_id: str, auth: AuthContext = Depends(get_auth)):
    """Nodes and edges for one contract, shaped for a force-directed graph."""
    _assert_owns_contract(contract_id, auth.org_id)
    return await fetch_network(queries.GET_CONTRACT_NETWORK, contract_id=contract_id)


@router.get("/renewals")
async def upcoming_renewals(
    auth: AuthContext = Depends(get_auth),
    days: int = Query(RENEWAL_LOOKAHEAD_DAYS, ge=1, le=730),
):
    """Auto-renewals landing inside the window — the query this product
    exists to answer."""
    return await run_read(
        queries.GET_AUTO_RENEWALS_BY_DEADLINE, org_id=auth.org_id, days=days
    )


@router.get("/high-risk")
async def high_risk_by_party(
    auth: AuthContext = Depends(get_auth),
    party: str = Query(..., min_length=1, max_length=200),
    min_score: int = Query(RISK_HIGH_THRESHOLD, ge=0, le=100),
):
    """Everything above `min_score` owed to or binding a named party."""
    return await run_read(
        queries.GET_HIGH_RISK_BY_PARTY,
        org_id=auth.org_id,
        party=party,
        min_score=min_score,
    )


@router.get("/cross-contract-exposure")
async def cross_contract_exposure(auth: AuthContext = Depends(get_auth)):
    """Parties you have indemnified in more than one agreement.

    This is the query no per-document tool can answer, and the reason the
    graph exists alongside the vector index: the risk is in the overlap
    between contracts, not inside any one of them.
    """
    return await run_read(queries.CROSS_CONTRACT_INDEMNIFICATION, org_id=auth.org_id)


@router.get("/party/{party_name}")
async def party_exposure(party_name: str, auth: AuthContext = Depends(get_auth)):
    """Total obligation count and financial exposure for one counterparty."""
    return await run_read(
        queries.GET_PARTY_EXPOSURE, org_id=auth.org_id, party=party_name
    )


@router.post("/query")
async def natural_language_query(
    body: GraphQueryRequest, auth: AuthContext = Depends(get_auth)
):
    """Natural language straight to Cypher, bypassing vector retrieval.

    Returns an empty result rather than an error when generation produces
    something unusable — the caller is a chat box, and a failed translation
    is a "no results" answer, not a server fault.
    """
    try:
        rows = await graph_search(body.query, auth.org_id)
    except UnsafeCypherError:
        raise HTTPException(400, "Generated query was not read-only and was rejected")
    return {"results": rows, "count": len(rows)}
