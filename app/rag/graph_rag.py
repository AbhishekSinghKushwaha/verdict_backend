"""Natural-language-to-Cypher retrieval leg.

This is the only place a model's output reaches the graph database, so the
guard matters more than the prompt. The prompt asks for read-only Cypher;
`app.graph.client.run_read` is what enforces it — and it now also covers the
self-correction retry, which previously executed unchecked. The one query
most likely to be malformed was the one nobody validated.
"""

from app.agents.llm import graph_llm
from app.core.constants import GRAPH_QUERY_LIMIT
from app.graph.client import UnsafeCypherError, run_read

SCHEMA = """Nodes: (:Contract {id, title}), (:Obligation {id, type, deadline,
amount_cents, risk_score}), (:Party {name, org_id})
Relationships: (Contract)-[:HAS_OBLIGATION]->(Obligation),
(Obligation)-[:BINDS]->(Party), (Obligation)-[:OWED_TO]->(Party)"""

PROMPT = """Convert this question into a single read-only Cypher query.
Schema:
{schema}
Rules: MATCH/RETURN only. Never CREATE, MERGE, DELETE, or SET.
Always filter parties by org_id = '{org_id}'. LIMIT {limit}.
Return ONLY the Cypher, no markdown.

Question: {query}"""

FIX_PROMPT = """This Cypher failed against Neo4j:

{cypher}

Error: {error}

Schema:
{schema}

Return only the corrected read-only query. No markdown, no explanation."""


def _clean(text: str) -> str:
    """Strip the markdown fences models add despite being told not to."""
    return text.replace("```cypher", "").replace("```", "").strip().strip("`").strip()


async def graph_search(query: str, org_id: str) -> list[dict]:
    """Translate, execute, and self-correct once on failure.

    Returns [] rather than raising for anything except an outright unsafe
    query: this is one leg of a hybrid search, and a failed translation
    should cost the other legs nothing.
    """
    try:
        resp = await graph_llm.ainvoke(
            PROMPT.format(
                schema=SCHEMA, org_id=org_id, query=query, limit=GRAPH_QUERY_LIMIT
            )
        )
    except Exception:
        return []

    cypher = _clean(resp.content)
    if not cypher:
        return []

    try:
        return await run_read(cypher)
    except UnsafeCypherError:
        # The model tried to write. Do not retry — the same prompt is as
        # likely to do it again, and this is worth surfacing rather than
        # silently returning "no results".
        raise
    except Exception as exc:
        first_error = exc

    # One self-correction pass, with the actual error fed back in. The
    # original retry never told the model what went wrong, leaving it to
    # guess at essentially the same query twice.
    try:
        fix = await graph_llm.ainvoke(
            FIX_PROMPT.format(
                cypher=cypher, error=str(first_error)[:500], schema=SCHEMA
            )
        )
        return await run_read(_clean(fix.content))
    except Exception:
        return []
