import numpy as np
from app.agents.llm import hyde_llm
from app.core.constants import HYDE_CLAUSE_COUNT, HYDE_MIN_CLAUSE_CHARS
from app.ingestion.embedder import _model, BGE_PREFIX

PROMPT = """You are a legal expert. Given this question, write 3 different
hypothetical contract clauses that would answer it. One per line, no numbering.

Question: {query}"""


async def hyde_enhanced_embedding(query: str) -> list[float]:
    try:
        resp = await hyde_llm.ainvoke(PROMPT.format(query=query))
        lines = resp.content.split("\n")
    except Exception:
        # HyDE is an enhancement, not a dependency. If the generation call
        # fails, embed the literal query — that is just the plain vector leg,
        # which is a fine thing for this leg to degrade into.
        lines = []

    fake_clauses = [
        line.strip() for line in lines
        if len(line.strip()) > HYDE_MIN_CLAUSE_CHARS
    ][:HYDE_CLAUSE_COUNT]
    if not fake_clauses:
        fake_clauses = [query]
    vecs = _model.encode(
        [BGE_PREFIX + c for c in fake_clauses], normalize_embeddings=True
    )
    mean = np.mean(vecs, axis=0)
    return (mean / np.linalg.norm(mean)).tolist()   # re-normalize after averaging