import httpx


def build_slack_blocks(ob: dict, contract_title: str, app_url: str) -> dict:
    days = ob.get("days_until_deadline", "?")
    return {
        "blocks": [
            {"type": "header", "text": {"type": "plain_text",
                "text": f"CONTRACT ALERT: {ob['type']} due in {days} days"}},
            {"type": "section", "fields": [
                {"type": "mrkdwn", "text": f"*Contract:*\n{contract_title}"},
                {"type": "mrkdwn", "text": f"*Party:*\n{ob.get('party','—')}"},
                {"type": "mrkdwn", "text": f"*Risk score:*\n{ob['risk_score']}/100"},
                {"type": "mrkdwn", "text": f"*Deadline:*\n{ob.get('deadline','—')}"},
            ]},
            {"type": "context", "elements": [
                {"type": "mrkdwn", "text": f"Risk reason: {ob.get('risk_reason','')}"},
            ]},
            {"type": "actions", "elements": [{
                "type": "button",
                "text": {"type": "plain_text", "text": "View in VERDICT"},
                "url": f"{app_url}/obligations/{ob['id']}",
                "style": "primary",
            }]},
        ]
    }


async def send_slack_alert(webhook_url: str, payload: dict) -> bool:
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(webhook_url, json=payload)
        return resp.status_code == 200