"""Preflight: confirm every model `app.agents.llm` assigns is actually
reachable on the provider it is assigned to.

    python -m scripts.check_models

Worth running before a demo. Free-tier providers rotate model ids without
notice, and the failure mode otherwise is a 404 surfacing mid-run as an empty
extraction — which looks exactly like a contract with no obligations.
"""

import sys

import httpx

from app.agents.llm import GROQ, NVIDIA, OPENROUTER
from app.core.config import get_settings

s = get_settings()

# Mirrors the agent assignments in app.agents.llm. The previous version
# checked qwen3-32b against NVIDIA, but the extractor is pointed at
# OpenRouter for it — so the one model most likely to be missing was being
# looked for in the wrong place.
REQUIRED = {
    NVIDIA: (s.nvidia_api_key, [
        "meta/llama-4-scout-17b-16e-instruct",        # planner
        "qwen/qwen3-coder-480b-a35b-instruct",        # graph / NL->Cypher
        "nvidia/nemotron-3-ultra-550b-a55b",          # risk scorer
    ]),
    OPENROUTER: (s.openrouter_api_key, [
        "qwen/qwen3-32b",                             # extractor (primary)
    ]),
    GROQ: (s.groq_api_key, [
        "llama-3.3-70b-versatile",                    # alerts + all fallbacks
        "llama-3.1-8b-instant",                       # HyDE
    ]),
}


def main() -> int:
    failures = 0
    for base, (key, models) in REQUIRED.items():
        try:
            resp = httpx.get(
                f"{base}/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout=15,
            )
            resp.raise_for_status()
            live = {m["id"] for m in resp.json()["data"]}
        except Exception as e:
            print(f"UNREACHABLE  {base} :: {type(e).__name__}: {e}")
            failures += len(models)
            continue

        for model in models:
            ok = model in live
            failures += not ok
            print(("OK       " if ok else "MISSING  ") + f"{base} :: {model}")

    print(f"\n{failures} problem(s)." if failures else "\nAll models reachable.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
