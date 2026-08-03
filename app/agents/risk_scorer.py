import asyncio

from app.agents.llm import scorer_llm
from app.agents.json_llm import call_json
from app.core.constants import (
    RISK_REASON_ON_FAILURE,
    RISK_SCORE_ON_FAILURE,
    SCORER_MAX_CONCURRENT as MAX_CONCURRENT,
    RiskLevel,
    clamp_risk_score,
    risk_level_for,
)

SYSTEM = """You are a legal risk assessor. Score this obligation 0-100.
Rubric:
- Financial exposure: >$100k adds 25-40 points
- Time sensitivity: deadline <30 days adds 20-30 points
- Legal complexity: indemnification 20, termination 15, payment 10
- Vagueness: unclear trigger conditions add 10-20 points
Return JSON: {"score": <int>, "reason": "<one sentence>"}"""


async def _score_one(ob: dict) -> dict:
    try:
        result = await call_json(scorer_llm, SYSTEM, str(ob))
        ob["risk_score"] = clamp_risk_score(result["score"])
        ob["risk_reason"] = result["reason"]
    except Exception:
        ob["risk_score"] = RISK_SCORE_ON_FAILURE
        ob["risk_reason"] = RISK_REASON_ON_FAILURE
    ob["risk_level"] = risk_level_for(ob["risk_score"]).value
    return ob


async def risk_scorer_node(state: dict) -> dict:
    sem = asyncio.Semaphore(MAX_CONCURRENT)
    async def guarded(o):
        async with sem:
            return await _score_one(o)
    scored = await asyncio.gather(*[guarded(o) for o in state["obligations"]])
    counts = {
        lvl: sum(1 for o in scored if o["risk_level"] == lvl.value)
        for lvl in RiskLevel
    }
    return {
        "scored_obligations": list(scored),
        "reasoning_trace": [
            f"RiskScorer: {counts[RiskLevel.HIGH]} high, "
            f"{counts[RiskLevel.MEDIUM]} medium, {counts[RiskLevel.LOW]} low"
        ],
    }