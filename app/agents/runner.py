"""Drives the compiled agent and streams its reasoning trace.

The trace is streamed rather than returned because analysis takes minutes:
watching the planner, extractor and scorer report in is the difference
between a progress bar and a spinner.

Ownership is verified here, once, before anything runs. The previous version
loaded clauses by `contract_id` alone — any authenticated user could stream
an analysis of any org's contract by guessing an id.
"""

from app.agents.dag import initial_state
from app.agents.graph import get_contract_agent
from app.db.supabase import get_supabase

# Columns the obligations table accepts. Anything else the extractor emitted
# (quote, risk_level, ...) is dropped rather than sent — PostgREST rejects
# the entire insert when it sees one unknown column.
PERSISTED_FIELDS = (
    "id", "clause_id", "type", "party", "counterparty", "frequency",
    "amount_cents", "currency", "deadline", "trigger_condition",
    "risk_score", "risk_reason",
)


async def run_agent_with_stream(contract_id: str, org_id: str):
    sb = get_supabase()

    contract = (
        sb.table("contracts").select("title")
        .eq("id", contract_id).eq("org_id", org_id)
        .limit(1).execute()
    ).data
    if not contract:
        raise ValueError("Contract not found")

    clauses = (
        sb.table("clauses").select("id,clause_type,text,page_num")
        .eq("contract_id", contract_id).execute()
    ).data or []
    if not clauses:
        yield "Runner: no indexed clauses yet — ingestion may still be running"
        return

    agent = await get_contract_agent()
    state = initial_state(contract_id, org_id, clauses, contract[0]["title"])
    config = {"configurable": {"thread_id": contract_id}}

    seen = 0
    final: dict = {}
    async for event in agent.astream(state, config=config, stream_mode="values"):
        final = event
        trace = event.get("reasoning_trace", [])
        # Only the lines added since the last event — stream_mode="values"
        # replays the whole accumulated list on every step.
        for line in trace[seen:]:
            yield line
        seen = len(trace)

    _persist(sb, contract_id, final.get("scored_obligations", []))


def _persist(sb, contract_id: str, obligations: list[dict]) -> None:
    """Upsert the run's obligations.

    Upsert rather than insert: the agent is re-runnable on the same contract
    (the SSE endpoint has no guard against it, and the checkpointer exists
    precisely to resume runs). Plain insert produced a fresh duplicate row
    set every time, which then disagreed with the MERGE-based Neo4j graph
    about how many obligations the contract has.
    """
    rows = [
        {**{k: ob.get(k) for k in PERSISTED_FIELDS}, "contract_id": contract_id}
        for ob in obligations
        if ob.get("id")
    ]
    if rows:
        sb.table("obligations").upsert(rows, on_conflict="id").execute()
