"""Topology of the contract analysis pipeline.

This module owns *shape* — which nodes exist, what order they run in, when a
run short-circuits. `app.agents.graph` owns *runtime* — compiling this with a
checkpointer. Splitting them means the topology can be imported and inspected
(or rendered as a diagram, or unit-tested) without a Redis connection.

    planner ─> extractor ─┬─(nothing found)─────────────> END
                          └─> risk_scorer ─> graph_builder ─┬─(no alertables)─> END
                                                            └─> alert_agent ─> END

Two ordering decisions worth stating outright:

1. `risk_scorer` runs *before* `graph_builder`. It used to be the other way
   around, which meant every Obligation node was written with `risk_score: 0`
   and nothing ever updated it — so `GET_HIGH_RISK_BY_PARTY`, which filters
   on `risk_score >= 70`, could only ever return nothing.

2. The two are sequential rather than a parallel fan-out even though they do
   not read each other's output. Scoring first and writing once is one pass
   over Neo4j; running them concurrently would need a second write pass to
   backfill the scores, which on Aura's free tier costs more than the
   overlap saves.
"""

from langgraph.graph import END, StateGraph

from app.agents.alert_agent import alert_agent_node
from app.agents.extractor import extractor_node
from app.agents.graph_builder import graph_builder_node
from app.agents.planner import planner_node
from app.agents.risk_scorer import risk_scorer_node
from app.agents.state import ContractState
from app.core.constants import (
    NODE_ALERT_AGENT,
    NODE_EXTRACTOR,
    NODE_GRAPH_BUILDER,
    NODE_PLANNER,
    NODE_RISK_SCORER,
    RiskLevel,
)

NODES = {
    NODE_PLANNER: planner_node,
    NODE_EXTRACTOR: extractor_node,
    NODE_RISK_SCORER: risk_scorer_node,
    NODE_GRAPH_BUILDER: graph_builder_node,
    NODE_ALERT_AGENT: alert_agent_node,
}


def route_after_extractor(state: ContractState) -> str:
    """Stop early when there is nothing to analyse.

    Short contracts and scanned pages that OCR'd badly both land here. Without
    this branch the run still costs a scorer pass, a Neo4j session and an
    alert pass to conclude the same thing.
    """
    if state.get("error"):
        return END
    if not state.get("obligations"):
        return END
    return NODE_RISK_SCORER


def route_after_graph_builder(state: ContractState) -> str:
    """Skip the alert agent unless something could actually fire.

    The alert agent makes one LLM call per candidate obligation. If nothing
    is above low risk with a deadline attached, that whole node is spend with
    no possible output — `alert_agent` would loop over the list and queue
    nothing.
    """
    if state.get("error"):
        return END
    alertable = any(
        ob.get("risk_level") != RiskLevel.LOW and ob.get("deadline")
        for ob in state.get("scored_obligations", [])
    )
    return NODE_ALERT_AGENT if alertable else END


def build_dag() -> StateGraph:
    """Assemble the uncompiled graph. Callers add the checkpointer."""
    dag = StateGraph(ContractState)

    for name, node in NODES.items():
        dag.add_node(name, node)

    dag.set_entry_point(NODE_PLANNER)
    dag.add_edge(NODE_PLANNER, NODE_EXTRACTOR)
    dag.add_conditional_edges(
        NODE_EXTRACTOR,
        route_after_extractor,
        {NODE_RISK_SCORER: NODE_RISK_SCORER, END: END},
    )
    dag.add_edge(NODE_RISK_SCORER, NODE_GRAPH_BUILDER)
    dag.add_conditional_edges(
        NODE_GRAPH_BUILDER,
        route_after_graph_builder,
        {NODE_ALERT_AGENT: NODE_ALERT_AGENT, END: END},
    )
    dag.add_edge(NODE_ALERT_AGENT, END)
    return dag


def initial_state(
    contract_id: str,
    org_id: str,
    clauses: list[dict],
    contract_title: str | None = None,
) -> ContractState:
    """Every key the state declares, initialised.

    LangGraph tolerates missing keys but the nodes do not — several index
    into `task_order` and `scored_obligations` directly, so a partial dict
    fails at the first node rather than at validation time.
    """
    return {
        "contract_id": contract_id,
        "contract_title": contract_title,
        "org_id": org_id,
        "raw_clauses": clauses,
        "task_order": [],
        "obligations": [],
        "scored_obligations": [],
        "graph_written": False,
        "alerts_fired": [],
        "reasoning_trace": [],
        "error": None,
    }
