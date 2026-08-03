from typing import TypedDict, Annotated
import operator


class ContractState(TypedDict):
    contract_id: str
    # Carried through so graph_builder can label the Contract node. Without
    # it every node was written title-less and the analytics queries, which
    # RETURN c.title, came back with nulls in the contract column.
    contract_title: str | None
    org_id: str
    raw_clauses: list[dict]
    task_order: list[str]
    obligations: list[dict]
    scored_obligations: list[dict]
    graph_written: bool
    alerts_fired: list[dict]
    # Annotated with operator.add: LangGraph APPENDS instead of
    # overwriting when multiple nodes write to this key.
    reasoning_trace: Annotated[list[str], operator.add]
    error: str | None
