import json
import re
from tenacity import retry, stop_after_attempt, wait_fixed
from langchain_core.messages import HumanMessage, SystemMessage


def _strip_fences(text: str) -> str:
    """Models wrap JSON in ```json fences despite instructions. Strip them.
    Also strips any leftover <think>...</think> blocks from reasoning
    models, a second line of defense behind enable_thinking: false."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    return match.group(1).strip() if match else text.strip()


@retry(stop=stop_after_attempt(2), wait=wait_fixed(1))
async def call_json(llm, system: str, user: str) -> dict | list:
    resp = await llm.ainvoke([
        SystemMessage(content=system + "\nReturn ONLY valid JSON. No prose, no markdown."),
        HumanMessage(content=user),
    ])
    return json.loads(_strip_fences(resp.content))