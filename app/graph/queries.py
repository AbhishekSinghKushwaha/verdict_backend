"""Parameterised Cypher for the read side of the knowledge graph.

Every query that can leak across tenants takes `$org_id`. `Party` is the only
label carrying `org_id` — the writer in `app.agents.graph_builder` puts it
there — so org scoping always traverses through a party node.

Nothing here is string-formatted. Values arrive as driver parameters, which
is what makes an injected party name a literal string rather than Cypher.
"""

# Auto-renewals landing inside the window.
#
# Previously this query had no org filter at all: any authenticated caller
# saw every tenant's renewal calendar. Scoping now runs through the party
# node, and DISTINCT is required because an obligation matches this pattern
# once per BINDS/OWED_TO edge.
GET_AUTO_RENEWALS_BY_DEADLINE = """
MATCH (c:Contract)-[:HAS_OBLIGATION]->(o:Obligation {type: 'renewal'})
MATCH (o)-[:BINDS|OWED_TO]->(p:Party {org_id: $org_id})
WHERE o.deadline IS NOT NULL
  AND date(datetime(o.deadline)) <= date() + duration({days: $days})
RETURN DISTINCT
  c.title       AS contract,
  o.id          AS obligation_id,
  o.deadline    AS deadline,
  o.risk_score  AS risk
ORDER BY deadline ASC
LIMIT 50
"""

# Obligations above a threshold involving a named party.
#
# Matches BINDS as well as OWED_TO: an obligation the party *owes* is exposure
# too, and the OWED_TO-only version silently halved the answer. The threshold
# is a parameter rather than a hardcoded 70 so it cannot drift away from
# RISK_HIGH_THRESHOLD in app.core.constants.
GET_HIGH_RISK_BY_PARTY = """
MATCH (c:Contract)-[:HAS_OBLIGATION]->(o:Obligation)-[rel:BINDS|OWED_TO]->(p:Party {org_id: $org_id})
WHERE o.risk_score >= $min_score
  AND toLower(p.name) CONTAINS toLower($party)
RETURN DISTINCT
  c.title       AS contract,
  o.id          AS obligation_id,
  o.type        AS type,
  o.risk_score  AS risk,
  o.deadline    AS deadline,
  type(rel)     AS relationship
ORDER BY risk DESC
LIMIT 50
"""

# One contract's neighbourhood, for the force-directed view.
#
# HAS_OBLIGATION is returned alongside BINDS/OWED_TO. Without it the frontend
# received the Contract node with no edge attaching it to anything and drew
# it floating unconnected.
GET_CONTRACT_NETWORK = """
MATCH (c:Contract {id: $contract_id})-[h:HAS_OBLIGATION]->(o:Obligation)
OPTIONAL MATCH (o)-[r:BINDS|OWED_TO]->(p:Party)
RETURN c, h, o, r, p
"""

# Parties indemnified under more than one agreement — the cross-document
# question a per-file tool structurally cannot answer.
CROSS_CONTRACT_INDEMNIFICATION = """
MATCH (p:Party {org_id: $org_id})<-[:BINDS]-(o:Obligation {type: 'indemnification'})
      <-[:HAS_OBLIGATION]-(c:Contract)
WITH p, collect(DISTINCT c.title) AS contracts, collect(DISTINCT o.id) AS obligations
WHERE size(contracts) > 1
RETURN
  p.name          AS party,
  contracts       AS contracts,
  size(contracts) AS contract_count,
  obligations     AS obligation_ids
ORDER BY contract_count DESC
"""

# Aggregate exposure to a single counterparty.
GET_PARTY_EXPOSURE = """
MATCH (p:Party {org_id: $org_id})<-[:BINDS|OWED_TO]-(o:Obligation)
WHERE toLower(p.name) CONTAINS toLower($party)
MATCH (c:Contract)-[:HAS_OBLIGATION]->(o)
RETURN
  p.name                      AS party,
  count(DISTINCT o)           AS obligation_count,
  count(DISTINCT c)           AS contract_count,
  sum(coalesce(o.amount_cents, 0)) AS total_exposure_cents,
  max(o.risk_score)           AS max_risk
ORDER BY total_exposure_cents DESC
LIMIT 20
"""
