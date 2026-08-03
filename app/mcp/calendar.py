import httpx

CAL_API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


async def create_deadline_event(ob: dict, contract_title: str, access_token: str) -> str:
    event = {
        "summary": f"⚠️ CONTRACT: {ob['type']} — {ob.get('party', '')}",
        "description": (
            f"Contract: {contract_title}\n"
            f"Risk: {ob['risk_score']}/100 — {ob.get('risk_reason','')}\n\n"
            f"{ob.get('normalized_text', '')}"
        ),
        "start": {"dateTime": ob["deadline"]},
        "end": {"dateTime": ob["deadline"]},
        "colorId": "11" if ob["risk_score"] >= 70 else "5",
        "reminders": {"useDefault": False, "overrides": [
            {"method": "email", "minutes": 7 * 24 * 60},
            {"method": "popup", "minutes": 24 * 60},
        ]},
    }
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            CAL_API, json=event,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        resp.raise_for_status()
        return resp.json()["id"]