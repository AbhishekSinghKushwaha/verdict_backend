import asyncio
import uuid

from app.agents.llm import extractor_llm
from app.agents.json_llm import call_json
from app.core.constants import (
    EXTRACTOR_BATCH_SIZE as BATCH_SIZE,
    EXTRACTOR_MAX_CONCURRENT as MAX_CONCURRENT,
    UNRANKED_CLAUSE_RANK,
)

SYSTEM = """You are a legal obligation extractor. You receive several
contract clauses, each with a clause_id. Extract every distinct
obligation from each. Return ONE JSON array covering all clauses:
[{
  "clause_id": "the id this obligation came from",
  "type": "payment|renewal|termination|indemnification|confidentiality|other",
  "party": "who must perform",
  "counterparty": "who benefits",
  "deadline": "ISO 8601 date or null",
  "amount_cents": integer or null,
  "currency": "USD",
  "frequency": "one-time|monthly|quarterly|annually|null",
  "trigger_condition": "what activates it, or null",
  "quote": "exact text supporting this"
}]
If a clause contains no obligations, simply omit it from the array."""


def _format_batch(clauses: list[dict]) -> str:
    return "\n\n---\n\n".join(
        f"clause_id: {c['id']}\nclause_type: {c['clause_type']}\n{c['text']}"
        for c in clauses
    )


async def _extract_batch(clauses: list[dict]) -> list[dict]:
    try:
        result = await call_json(extractor_llm, SYSTEM, _format_batch(clauses))
        items = result if isinstance(result, list) else [result]
        valid_ids = {c["id"] for c in clauses}
        # Discard hallucinated clause_ids — batching's one failure mode
        kept = [o for o in items if o.get("clause_id") in valid_ids]
        # Mint the obligation id here, at the point of creation.
        #
        # Nothing downstream can invent it later and stay consistent: the
        # Neo4j MERGE key, the Postgres primary key and the alert's
        # obligation_id must all be the same value. Previously none of them
        # were set — graph_builder wrote every Obligation node with id "",
        # and every queued alert pointed at obligation_id null.
        for o in kept:
            o["id"] = str(uuid.uuid4())
        return kept
    except Exception:
        return []   # one bad batch never kills the run


async def extractor_node(state: dict) -> dict:
    ordered = sorted(
        state["raw_clauses"],
        key=lambda c: state["task_order"].index(c["clause_type"])
        if c["clause_type"] in state["task_order"] else UNRANKED_CLAUSE_RANK,
    )
    batches = [ordered[i:i + BATCH_SIZE] for i in range(0, len(ordered), BATCH_SIZE)]

    sem = asyncio.Semaphore(MAX_CONCURRENT)

    async def guarded(batch):
        async with sem:
            return await _extract_batch(batch)

    results = await asyncio.gather(*[guarded(b) for b in batches])
    obligations = [o for sub in results for o in sub]
    return {
        "obligations": obligations,
        "reasoning_trace": [
            f"Extractor: {len(obligations)} obligations from "
            f"{len(ordered)} clauses in {len(batches)} batches"
        ],
    }