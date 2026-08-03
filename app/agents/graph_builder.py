from rapidfuzz import fuzz

from app.core.constants import UNKNOWN_PARTY
from app.db.neo4j import get_neo4j

# NOTE: we do NOT ask the LLM to write raw Cypher here. Parameterized
# templates are injection-safe and deterministic. The LLM writes Cypher
# only in the read-side nl_to_cypher path, where a syntax error just means
# an empty search result, not corrupted data.

# MERGE on the obligation id, not CREATE.
#
# CREATE meant re-running the agent on one contract — which the SSE endpoint
# makes trivially easy, and which the checkpointer explicitly supports —
# duplicated every Obligation node instead of updating it. It also collided
# with the uniqueness constraint in app.graph.client.CONSTRAINTS. MERGE +
# SET is idempotent: a second run corrects the node rather than doubling it.
MERGE_OBLIGATION = """
MERGE (c:Contract {id: $contract_id})
  ON CREATE SET c.title = $contract_title
MERGE (p:Party {name: $party, org_id: $org_id})
MERGE (cp:Party {name: $counterparty, org_id: $org_id})
MERGE (o:Obligation {id: $obligation_id})
SET o.type = $type,
    o.deadline = $deadline,
    o.amount_cents = $amount_cents,
    o.currency = $currency,
    o.trigger_condition = $trigger_condition,
    o.risk_score = $risk_score,
    o.risk_reason = $risk_reason,
    o.contract_id = $contract_id
MERGE (c)-[:HAS_OBLIGATION]->(o)
MERGE (o)-[:BINDS]->(p)
MERGE (o)-[:OWED_TO]->(cp)
"""

FUZZY_MATCH_THRESHOLD = 88


async def _resolve_party(session, name: str, org_id: str, known: list[str]) -> str:
    """Fuzzy entity resolution: 'Acme Corp' should merge into an existing
    'Acme Corporation' node instead of duplicating.

    `known` is passed in and mutated by the caller rather than re-queried per
    obligation. The previous version ran a full party scan for every party of
    every obligation — 2N round trips to Aura per contract — and still missed
    duplicates *within* one run, because two new spellings of the same party
    in the same batch never saw each other.
    """
    for candidate in known:
        if fuzz.token_sort_ratio(name.lower(), candidate.lower()) > FUZZY_MATCH_THRESHOLD:
            return candidate
    known.append(name)
    return name


async def graph_builder_node(state: dict) -> dict:
    driver = get_neo4j()
    # Runs after risk_scorer, so scored_obligations is the richer list. The
    # fallback keeps the node usable if the DAG is ever reordered.
    obligations = state.get("scored_obligations") or state.get("obligations") or []
    written = 0

    async with driver.session() as session:
        result = await session.run(
            "MATCH (p:Party {org_id: $org_id}) RETURN p.name AS name",
            org_id=state["org_id"],
        )
        known = [r["name"] async for r in result]

        for ob in obligations:
            if not ob.get("id"):
                continue        # no stable id means no idempotent MERGE target
            party = await _resolve_party(
                session, ob.get("party") or UNKNOWN_PARTY, state["org_id"], known
            )
            cparty = await _resolve_party(
                session, ob.get("counterparty") or UNKNOWN_PARTY, state["org_id"], known
            )
            await session.run(
                MERGE_OBLIGATION,
                contract_id=state["contract_id"],
                contract_title=state.get("contract_title") or state["contract_id"],
                org_id=state["org_id"],
                obligation_id=ob["id"],
                party=party,
                counterparty=cparty,
                type=ob.get("type") or "other",
                deadline=ob.get("deadline"),
                amount_cents=ob.get("amount_cents"),
                currency=ob.get("currency"),
                trigger_condition=ob.get("trigger_condition"),
                risk_score=ob.get("risk_score", 0),
                risk_reason=ob.get("risk_reason"),
            )
            written += 1

    return {
        "graph_written": True,
        "reasoning_trace": [
            f"GraphBuilder: wrote {written} obligations, "
            f"{len(known)} distinct parties in org graph"
        ],
    }
