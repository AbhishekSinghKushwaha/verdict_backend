from datetime import datetime, timedelta, timezone

from app.agents.llm import alert_llm
from app.agents.json_llm import call_json
from app.core.constants import (
    ALERT_HORIZON_DAYS,
    AlertChannel,
    AlertStatus,
    RiskLevel,
)
from app.db.supabase import get_supabase

SYSTEM = """Generate alert payloads for a contract obligation. Return JSON:
{"slack_text": "<=200 char urgent summary",
 "calendar_description": "full context paragraph"}"""


def _parse_deadline(value) -> datetime | None:
    """Coerce whatever the extractor emitted into a comparable UTC datetime.

    The model is asked for ISO 8601 and mostly complies, but a bare date or a
    trailing 'Z' both used to raise here — inside a bare `for` loop with no
    try, which took down the whole node and lost every alert after the first
    malformed date.
    """
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


async def alert_agent_node(state: dict) -> dict:
    cutoff = datetime.now(timezone.utc) + timedelta(days=ALERT_HORIZON_DAYS)
    sb = get_supabase()
    queued = []

    for ob in state.get("scored_obligations", []):
        if ob.get("risk_level") == RiskLevel.LOW or not ob.get("deadline"):
            continue
        if not ob.get("id"):
            continue        # an alert with no obligation to point at is noise
        deadline = _parse_deadline(ob["deadline"])
        if deadline is None or deadline > cutoff:
            continue

        try:
            payload = await call_json(alert_llm, SYSTEM, str(ob))
        except Exception:
            # Copy generation failing should not drop the alert — the
            # approval UI can render from the obligation itself.
            payload = {"slack_text": None, "calendar_description": None}

        # Human approval gate: insert as pending, NEVER auto-fire.
        # Approval and dispatch happen in app.api.obligations, behind an
        # explicit operator action.
        sb.table("alerts").insert({
            "org_id": state["org_id"],
            "obligation_id": ob["id"],
            "channel": AlertChannel.SLACK.value,
            "payload": payload,
            "status": AlertStatus.PENDING.value,
        }).execute()
        queued.append(ob["id"])

    return {
        "alerts_fired": queued,
        "reasoning_trace": [f"AlertAgent: {len(queued)} alerts queued (pending approval)"],
    }