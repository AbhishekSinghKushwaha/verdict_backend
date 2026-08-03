"""Obligation queries and the human approval gate for alerts.

Tenancy note: `obligations` has no `org_id` column — it is scoped through
`contract_id`. Every read here therefore resolves the caller's contract ids
first and filters on them. Skipping that step is a cross-tenant data leak,
not a missing filter, which is why it lives in one helper rather than being
retyped per endpoint.
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.auth import AuthContext, get_auth
from app.core.config import get_settings
from app.core.constants import (
    AlertChannel,
    AlertStatus,
    ObligationType,
    RiskLevel,
    risk_level_for,
    score_range_for,
)
from app.db.supabase import get_supabase
from app.mcp.slack import build_slack_blocks, send_slack_alert
from app.models.obligations import AlertDecision, AlertOut, ObligationOut

router = APIRouter()
settings = get_settings()


def _org_contract_ids(org_id: str) -> list[str]:
    res = get_supabase().table("contracts").select("id").eq("org_id", org_id).execute()
    return [row["id"] for row in (res.data or [])]


def _decorate(row: dict) -> dict:
    """Attach the derived fields the DB does not store.

    `ObligationOut` computes these itself for the JSON responses. This exists
    for the one consumer that takes a raw dict instead: the Slack block
    builder, which reads `days_until_deadline` off the obligation directly.
    """
    score = row.get("risk_score") or 0
    row["risk_level"] = risk_level_for(score).value
    deadline = row.get("deadline")
    row["days_until_deadline"] = None
    if deadline:
        try:
            parsed = datetime.fromisoformat(str(deadline).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            row["days_until_deadline"] = (parsed - datetime.now(timezone.utc)).days
        except ValueError:
            pass
    return row


# --------------------------------------------------------------------------
# Alerts — declared before /{obligation_id} so the literal paths win the
# route match. FastAPI resolves in declaration order, and "/alerts/pending"
# is a perfectly good value for an {obligation_id} placeholder.
# --------------------------------------------------------------------------

@router.get("/alerts/pending", response_model=list[AlertOut])
async def list_pending_alerts(auth: AuthContext = Depends(get_auth)):
    """The approval queue. The alert agent only ever writes rows in this
    state; nothing leaves the system without passing through here."""
    res = (
        get_supabase().table("alerts").select("*")
        .eq("org_id", auth.org_id)
        .eq("status", AlertStatus.PENDING.value)
        .order("created_at", desc=True)
        .execute()
    )
    return res.data or []


def _load_alert(alert_id: str, org_id: str) -> dict:
    res = (
        get_supabase().table("alerts").select("*")
        .eq("id", alert_id).eq("org_id", org_id)
        .limit(1).execute()
    )
    if not res.data:
        raise HTTPException(404, "Alert not found")
    return res.data[0]


@router.post("/alerts/{alert_id}/approve", response_model=AlertDecision)
async def approve_alert(alert_id: str, auth: AuthContext = Depends(get_auth)):
    """Approve and dispatch. This is the only code path that actually sends.

    A delivery failure is recorded as FAILED rather than rolled back to
    PENDING: an operator needs to see that their approval was acted on and
    did not land, otherwise it silently reappears in the queue as if the
    decision were never made.
    """
    sb = get_supabase()
    alert = _load_alert(alert_id, auth.org_id)
    if alert["status"] != AlertStatus.PENDING.value:
        raise HTTPException(409, f"Alert already {alert['status']}")

    if alert.get("channel") != AlertChannel.SLACK.value:
        raise HTTPException(501, f"Channel not deliverable yet: {alert.get('channel')}")
    if not settings.slack_webhook_url:
        raise HTTPException(503, "SLACK_WEBHOOK_URL is not configured")

    obligation, contract_title = _alert_context(alert)
    blocks = build_slack_blocks(
        _decorate(obligation), contract_title, settings.api_base_url
    )
    payload = alert.get("payload") or {}
    if payload.get("slack_text"):
        blocks["text"] = payload["slack_text"]        # notification fallback text

    delivered = await send_slack_alert(settings.slack_webhook_url, blocks)
    status = AlertStatus.SENT if delivered else AlertStatus.FAILED

    # Only `status` is written. Audit columns (approved_by, sent_at) are worth
    # adding to the schema, but this endpoint must not assume columns that
    # may not exist yet — PostgREST rejects the whole update if one is absent.
    sb.table("alerts").update({"status": status.value}).eq("id", alert_id).execute()

    return AlertDecision(
        alert_id=alert_id,
        status=status,
        delivered=delivered,
        detail=None if delivered else "Slack webhook rejected the payload",
    )


@router.post("/alerts/{alert_id}/dismiss", response_model=AlertDecision)
async def dismiss_alert(alert_id: str, auth: AuthContext = Depends(get_auth)):
    sb = get_supabase()
    alert = _load_alert(alert_id, auth.org_id)
    if alert["status"] != AlertStatus.PENDING.value:
        raise HTTPException(409, f"Alert already {alert['status']}")

    sb.table("alerts").update(
        {"status": AlertStatus.DISMISSED.value}
    ).eq("id", alert_id).execute()
    return AlertDecision(alert_id=alert_id, status=AlertStatus.DISMISSED)


def _alert_context(alert: dict) -> tuple[dict, str]:
    """Resolve the obligation and its contract title for rendering."""
    sb = get_supabase()
    obligation_id = alert.get("obligation_id")
    if not obligation_id:
        raise HTTPException(422, "Alert has no obligation attached")

    ob_res = sb.table("obligations").select("*").eq("id", obligation_id).limit(1).execute()
    if not ob_res.data:
        raise HTTPException(404, "Obligation behind this alert no longer exists")
    obligation = ob_res.data[0]

    c_res = (
        sb.table("contracts").select("title")
        .eq("id", obligation["contract_id"]).limit(1).execute()
    )
    title = c_res.data[0]["title"] if c_res.data else "Unknown contract"
    return obligation, title


# --------------------------------------------------------------------------
# Obligations
# --------------------------------------------------------------------------

@router.get("", response_model=list[ObligationOut])
async def list_obligations(
    auth: AuthContext = Depends(get_auth),
    contract_id: str | None = Query(None),
    type: ObligationType | None = Query(None),
    risk_level: RiskLevel | None = Query(None),
    due_within_days: int | None = Query(None, ge=0, le=3650),
    limit: int = Query(100, ge=1, le=500),
):
    """Filtered obligation list across the org's whole portfolio.

    `risk_level` filters by score range rather than equality: the level is
    derived, so there is no column to match on.
    """
    owned = _org_contract_ids(auth.org_id)
    if contract_id:
        if contract_id not in owned:
            raise HTTPException(404, "Contract not found")
        contract_ids = [contract_id]
    else:
        contract_ids = owned
    if not contract_ids:
        return []

    q = get_supabase().table("obligations").select("*").in_("contract_id", contract_ids)
    if type:
        q = q.eq("type", type.value)
    if risk_level:
        low, high = score_range_for(risk_level)
        q = q.gte("risk_score", low).lte("risk_score", high)
    if due_within_days is not None:
        cutoff = datetime.now(timezone.utc) + timedelta(days=due_within_days)
        q = q.not_.is_("deadline", "null").lte("deadline", cutoff.isoformat())

    res = q.order("risk_score", desc=True).limit(limit).execute()
    return res.data or []


@router.get("/upcoming", response_model=list[ObligationOut])
async def upcoming_obligations(
    auth: AuthContext = Depends(get_auth),
    days: int = Query(30, ge=1, le=365),
):
    """Deadline-ordered view for the dashboard — what bites soonest, not
    what scores highest."""
    contract_ids = _org_contract_ids(auth.org_id)
    if not contract_ids:
        return []
    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=days)
    res = (
        get_supabase().table("obligations").select("*")
        .in_("contract_id", contract_ids)
        .not_.is_("deadline", "null")
        .gte("deadline", now.isoformat())
        .lte("deadline", cutoff.isoformat())
        .order("deadline", desc=False)
        .execute()
    )
    return res.data or []


@router.get("/{obligation_id}", response_model=ObligationOut)
async def get_obligation(obligation_id: str, auth: AuthContext = Depends(get_auth)):
    res = (
        get_supabase().table("obligations").select("*")
        .eq("id", obligation_id).limit(1).execute()
    )
    if not res.data:
        raise HTTPException(404, "Obligation not found")
    obligation = res.data[0]
    # Ownership is checked after the fetch because the tenancy key is on the
    # parent contract, not on this row.
    if obligation["contract_id"] not in _org_contract_ids(auth.org_id):
        raise HTTPException(404, "Obligation not found")
    return obligation
