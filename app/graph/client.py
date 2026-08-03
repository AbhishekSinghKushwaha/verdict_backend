"""Execution helpers over the Neo4j async driver.

`app.db.neo4j` owns the driver lifecycle; this module owns how queries are
run against it. Keeping them apart means the read guard below sits on the
one path every caller has to go through, instead of being re-implemented in
`graph_rag`, the API router and anywhere else that grew a session block.
"""

from typing import Any

from neo4j import AsyncDriver
from neo4j.exceptions import Neo4jError

from app.core.constants import CYPHER_WRITE_KEYWORDS
from app.db.neo4j import get_neo4j

# The graph is written only through the parameterised templates in
# `app.agents.graph_builder`. Everything else — including anything an LLM
# generated — comes through run_read and is checked first.
CONSTRAINTS = (
    "CREATE CONSTRAINT contract_id IF NOT EXISTS "
    "FOR (c:Contract) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT obligation_id IF NOT EXISTS "
    "FOR (o:Obligation) REQUIRE o.id IS UNIQUE",
    "CREATE INDEX party_org IF NOT EXISTS "
    "FOR (p:Party) ON (p.org_id, p.name)",
    "CREATE INDEX obligation_deadline IF NOT EXISTS "
    "FOR (o:Obligation) ON (o.deadline)",
)


class UnsafeCypherError(ValueError):
    """Raised when a query that must be read-only contains a write clause."""


def is_read_only(cypher: str) -> bool:
    """Reject mutations before they reach the driver.

    Substring matching over-rejects — a query with a `name` property called
    'creator' trips the `create` check. That trade is intentional: a false
    positive costs one empty result set, a false negative costs the graph.
    """
    lowered = cypher.lower()
    return not any(kw in lowered for kw in CYPHER_WRITE_KEYWORDS)


async def run_read(cypher: str, **params: Any) -> list[dict]:
    """Run a read query and materialise it into plain dicts.

    Records are consumed inside the session — a lazy generator would be
    handed back with its transaction already closed.
    """
    if not is_read_only(cypher):
        raise UnsafeCypherError("Write clause in a read-only query")
    driver: AsyncDriver = get_neo4j()
    async with driver.session() as session:
        result = await session.run(cypher, **params)
        return [record.data() async for record in result]


async def run_write(cypher: str, **params: Any) -> dict[str, int]:
    """Run a write query and return the summary counters. Only the
    parameterised templates in `graph_builder` should call this."""
    driver: AsyncDriver = get_neo4j()
    async with driver.session() as session:
        result = await session.run(cypher, **params)
        summary = await result.consume()
        counters = summary.counters
        return {
            "nodes_created": counters.nodes_created,
            "relationships_created": counters.relationships_created,
            "properties_set": counters.properties_set,
        }


async def fetch_network(cypher: str, **params: Any) -> dict[str, list[dict]]:
    """Project a node/relationship query into the {nodes, edges} shape the
    frontend force graph expects.

    Neo4j returns the same node once per matching path, so nodes are
    de-duplicated by element_id while edges are kept as-is — a repeated
    relationship between the same pair is genuinely a separate row.
    """
    driver: AsyncDriver = get_neo4j()
    nodes: list[dict] = []
    edges: list[dict] = []
    seen: set[str] = set()

    async with driver.session() as session:
        result = await session.run(cypher, **params)
        async for record in result:
            for value in record.values():
                if hasattr(value, "labels"):                  # a Node
                    if value.element_id in seen:
                        continue
                    seen.add(value.element_id)
                    nodes.append({
                        "id": value.element_id,
                        "label": next(iter(value.labels), "Node"),
                        "props": dict(value),
                    })
                elif hasattr(value, "type") and hasattr(value, "start_node"):
                    edges.append({
                        "source": value.start_node.element_id,
                        "target": value.end_node.element_id,
                        "type": value.type,
                    })

    # An edge whose endpoints were never returned would dangle in the UI.
    edges = [e for e in edges if e["source"] in seen and e["target"] in seen]
    return {"nodes": nodes, "edges": edges}


async def verify_connectivity() -> bool:
    try:
        await get_neo4j().verify_connectivity()
        return True
    except Neo4jError:
        return False
    except Exception:
        return False


async def ensure_schema() -> None:
    """Idempotent constraint/index creation. Safe to call on every boot; the
    uniqueness constraint on Obligation.id is what stops re-running the agent
    on one contract from duplicating its whole obligation set."""
    driver: AsyncDriver = get_neo4j()
    async with driver.session() as session:
        for statement in CONSTRAINTS:
            await session.run(statement)
