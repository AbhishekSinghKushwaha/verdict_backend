from langchain_openai import ChatOpenAI
from app.core.config import get_settings
from app.agents.fallback import FallbackChat

s = get_settings()


def _llm(base_url: str, api_key: str, model: str, max_tokens: int = 2000, **extra):
    """Provider-agnostic client. Any OpenAI-compatible endpoint works:
    swap base_url + api_key + model and nothing else changes.
    **extra passes provider-specific kwargs (e.g. extra_body for
    NVIDIA reasoning-model flags) straight through to ChatOpenAI."""
    return ChatOpenAI(model=model, base_url=base_url, api_key=api_key,
                      temperature=0, max_tokens=max_tokens, timeout=60,
                      max_retries=2, **extra)


# Endpoint registry — add new providers here as one-liners:
GROQ   = "https://api.groq.com/openai/v1"
NVIDIA = "https://integrate.api.nvidia.com/v1"
OPENROUTER = "https://openrouter.ai/api/v1"
# CEREBRAS   = "https://api.cerebras.ai/v1"
# OLLAMA     = "http://localhost:11434/v1"

# Agent → model assignments.
# NVIDIA hosts the heavyweight models from your model table;
# Groq serves the fast, short-output agents at LPU speed.
planner_llm   = _llm(NVIDIA, s.nvidia_api_key, "meta/llama-4-scout-17b-16e-instruct")
extractor_llm = _llm(OPENROUTER, s.openrouter_api_key, "qwen/qwen3-32b")
graph_llm     = _llm(NVIDIA, s.nvidia_api_key, "qwen/qwen3-coder-480b-a35b-instruct")

# Nemotron 3 Ultra is a REASONING model. Without enable_thinking: false,
# chain-of-thought text leaks into message content and breaks JSON parsing.
scorer_llm    = _llm(NVIDIA, s.nvidia_api_key, "nvidia/nemotron-3-ultra-550b-a55b",
                     extra_body={"chat_template_kwargs": {"enable_thinking": False}})

alert_llm     = _llm(GROQ, s.groq_api_key, "llama-3.3-70b-versatile")   # native tool calling
hyde_llm      = _llm(GROQ, s.groq_api_key, "llama-3.1-8b-instant", 500) # speed matters most

extractor_llm = FallbackChat(
    primary=extractor_llm,
    backup=_llm(GROQ, s.groq_api_key, "llama-3.3-70b-versatile"),
)
scorer_llm = FallbackChat(
    primary=scorer_llm,
    backup=_llm(GROQ, s.groq_api_key, "llama-3.3-70b-versatile"),
)