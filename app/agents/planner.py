from app.agents.llm import planner_llm
from app.agents.json_llm import call_json
from app.core.constants import PRIORITY_CLAUSE_ORDER as PRIORITY_DEFAULT

SYSTEM = """You are the planning agent of a contract analysis system.
Given the clause types present in a contract, output a JSON object:
{"task_order": [...], "rationale": "one sentence"}
Order by business risk: renewals and payments before boilerplate."""


async def planner_node(state: dict) -> dict:
    types_present = sorted({c["clause_type"] for c in state["raw_clauses"]})
    try:
        result = await call_json(
            planner_llm, SYSTEM,
            f"Clause types present: {types_present}"
        )
        order = [t for t in result["task_order"] if t in types_present]
    except Exception:
        order = [t for t in PRIORITY_DEFAULT if t in types_present]  # fallback

    return {
        "task_order": order,
        "reasoning_trace": [
            f"Planner: identified {len(order)} clause types. Order: {', '.join(order)}"
        ],
    }