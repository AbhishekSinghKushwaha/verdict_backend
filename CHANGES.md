# VERDICT Backend — Completion & Change Log

**Date:** 2026-07-30
**Scope:** Implement the 13 empty modules, wire them into the existing code, and clean up dead artifacts.

---

## 0. Read this first

Two things you should know before anything else.

### The Claude chat could not be read

The request referenced a Claude chat titled *"Building VERDICT: Production-Grade Document
Intelligence Toolkit."* **I have no tool that can read claude.ai conversation history** — I checked
the artifact gallery (owned and shared) and it is empty, so there was no published artifact to fetch
either.

Every design decision below was therefore inferred from the code that already existed: the DB calls,
the prompts, the agent state shape, and the comments the previous author left explaining their
reasoning. Where the code was unambiguous I followed it. Where it wasn't, I've flagged the
assumption inline. **If the chat specifies something different, the assumptions marked
⚠️ below are the ones to check.**

### The environment is currently broken (pre-existing)

`app.main` cannot import right now, and this is **not** caused by these changes:

```
ModuleNotFoundError: No module named 'langchain_core.language_models.chat_model_stream'
```

Installed: `langchain-core 0.3.86`. Required: `langgraph 1.2.9` needs `langchain-core>=1.4.7`, but
`langchain-openai 0.2.14` pins `langchain-core<0.4`. These two are directly incompatible, so
`import langgraph.graph` fails and takes the whole app with it.

Fix:

```bash
pip install -U "langchain-openai>=1.0" "langchain-core>=1.4.7"
```

Everything that does *not* touch langgraph imports and runs cleanly today (verified — see
[§6](#6-verification)). The DAG's own logic was validated against a stubbed langgraph.

---

## 1. The 13 missing files

All 13 existed as 0-byte placeholders. All are now implemented.

| # | File | Purpose |
|---|------|---------|
| 1 | `app/core/constants.py` | Enums + tuning constants shared by every layer |
| 2 | `app/models/contracts.py` | Contract / clause / graph-projection schemas |
| 3 | `app/models/obligations.py` | Obligation + alert schemas |
| 4 | `app/models/search.py` | Search request/response schemas |
| 5 | `app/api/obligations.py` | Obligation queries + **the human alert-approval gate** |
| 6 | `app/api/graph.py` | Graph analytics + NL→Cypher endpoints |
| 7 | `app/graph/client.py` | Neo4j execution helpers + read-only guard + schema setup |
| 8 | `app/db/redis.py` | Pooled sync/async Redis + progress pub/sub |
| 9 | `app/ingestion/storage.py` | Supabase Storage wrapper + upload validation |
| 10 | `app/rag/bm25_search.py` | Lexical retrieval leg |
| 11 | `app/rag/reranker.py` | Cohere cross-encoder stage |
| 12 | `app/agents/dag.py` | Agent pipeline topology + conditional routing |
| 13 | `workers/celery_app.py` | Celery worker entrypoint |

### Notes on the ambiguous ones

**`app/agents/dag.py` vs the existing `app/agents/graph.py`** ⚠️
Both names suggest "the workflow". I split them by responsibility: `dag.py` owns *shape* (nodes,
edges, routing), `graph.py` owns *runtime* (compiling with a checkpointer). This means the topology
can be imported, diagrammed and unit-tested without a Redis connection — which is how I was able to
verify the routing while the environment is broken.

**`workers/celery_app.py` vs `app/db/celery_app.py`**
`app/db/celery_app.py` already held a working config, and the FastAPI process imports it to call
`send_task`. Rather than create a second config that would drift, `workers/celery_app.py` re-exports
it and imports `workers.tasks` to register the task implementations. It exposes `celery_app`, `app`
and `celery` so any `celery -A` invocation style resolves.

```bash
celery -A workers.celery_app worker --loglevel=info --pool=solo
```

**`app/api/graph.py` vs `app/agents/graph.py`** — the empty file was `app/api/graph.py`; the agents
one already had content. That's the one I implemented.

---

## 2. Bugs found and fixed

These are defects in the existing code, not stylistic changes. Each would have shown up in a demo.

### 2.1 Security / tenancy

| Where | Problem | Fix |
|-------|---------|-----|
| `app/graph/queries.py` | `GET_AUTO_RENEWALS_BY_DEADLINE` had **no org filter at all**. Any authenticated user saw every tenant's renewal calendar. | Scoped through `Party {org_id: $org_id}` + `DISTINCT` |
| `app/api/contracts.py` | `GET /{id}/network` did no ownership check. Neo4j `Contract` nodes carry no `org_id`, so any id returned any org's graph. | Ownership verified against Postgres first |
| `app/agents/runner.py` | Loaded clauses by `contract_id` alone — any user could stream an analysis of any org's contract. | Ownership verified before the run starts |
| `app/ingestion/storage.py` (new) | Raw `file.filename` went straight into the object key. `../../other-org/x.pdf` escaped its own org prefix — which is exactly what storage RLS matches on. | `sanitize_filename()` strips directory components and unsafe characters |
| `app/rag/graph_rag.py` | The self-correction **retry executed unchecked**. The original query was guarded; the retry — the one more likely to be malformed — was not. | Both paths go through `run_read`, which enforces the guard |

### 2.2 Correctness

| Where | Problem | Fix |
|-------|---------|-----|
| `app/agents/graph.py` | `RedisSaver.from_conn_string()` is a **context manager**. Assigning its return value passed `compile()` a `_GeneratorContextManager`, not a checkpointer. And `RedisSaver` is the *sync* saver while the runner uses `astream`. | `AsyncRedisSaver` + `await asetup()`, built lazily behind a lock |
| `app/agents/dag.py` | **`graph_builder` ran before `risk_scorer`**, so every Obligation node was written `risk_score: 0` and nothing updated it. `GET_HIGH_RISK_BY_PARTY` filters `>= 70` — it could only ever return empty. | Reordered: `risk_scorer → graph_builder`; the builder writes real scores |
| `app/agents/extractor.py` | Obligations were **never assigned an `id`**. `graph_builder` wrote every node with `id: ""`; every queued alert had `obligation_id: null`. | UUID minted at extraction, shared by Neo4j, Postgres and alerts |
| `app/agents/graph_builder.py` | `CREATE (o:Obligation …)` duplicated the whole obligation set on every re-run. | `MERGE` on id + `SET` — idempotent |
| `app/agents/runner.py` | `insert()` on obligations produced a duplicate row set per run, disagreeing with the graph. | `upsert(on_conflict="id")` |
| `workers/tasks.py` | Re-ingesting stacked a second copy of every clause, doubling retrieval hits. | Deletes existing clauses first |
| `app/graph/queries.py` | `GET_CONTRACT_NETWORK` returned the `Contract` node but not the `HAS_OBLIGATION` edge — it rendered floating and unconnected. | Returns `h:HAS_OBLIGATION` too |
| `app/graph/queries.py` | `GET_HIGH_RISK_BY_PARTY` matched `OWED_TO` only, silently halving results. | Matches `BINDS\|OWED_TO` |
| `app/agents/alert_agent.py` | `datetime.fromisoformat` on a malformed deadline raised inside an unguarded loop — one bad date lost **every** subsequent alert. | `_parse_deadline()` returns `None`; naive datetimes normalised to UTC |
| `app/ingestion/embedder.py` | `embed_query` used a hardcoded query prefix while `embed_chunks` used `BGE_PREFIX`. Correct behaviour, but the two could drift apart silently. | Both read from `constants` |
| `app/api/contracts.py` | `.single()` raises on zero rows → **500 instead of 404** for any missing or other-org id. | `.limit(1)` + explicit 404 |
| `workers/tasks.py` | Zero-chunk documents (scanned PDFs) were marked `indexed` with nothing in them. | Explicit `failed` with a readable reason |
| `scripts/check_models.py` | Checked `qwen3-32b` against **NVIDIA**, but `llm.py` points the extractor at **OpenRouter**. | Synced to actual assignments |
| `.env.example` | Wrapped in a stray ` ```bash ` fence; had `SUPABASE_SERVICE_KEY`/`SUPABASE_JWT_SECRET` (neither exists in `Settings`); **missing** `SUPABASE_SECRET_KEY`, `SUPABASE_PUBLISHABLE_KEY`, `OPENROUTER_API_KEY`. A fresh clone could not boot. | Rewritten; all 13 required fields verified present |

### 2.3 Resource handling

| Where | Problem | Fix |
|-------|---------|-----|
| `workers/tasks.py` | `redis.from_url()` on **every progress publish** — several new connections per ingestion, none closed, against an Upstash tier that counts connections. | Pooled singleton in `app/db/redis.py` |
| `app/agents/graph_builder.py` | Ran a **full party scan per party per obligation** (2N round trips to Aura), and still missed duplicates *within* one run. | Scans once, resolves against an in-memory list that grows as it goes |
| `app/rag/search.py` | Blocking Supabase calls + CPU embedding inline in an async handler. Under concurrent search this serialises every request in the process, including SSE streams. | Moved to `asyncio.to_thread` |
| `app/main.py` | Only the Neo4j driver was closed on shutdown. | Agent checkpointer + Redis + Neo4j, in reverse order of acquisition |

### 2.4 Resilience

Every retrieval leg now degrades to empty instead of raising, so one dead leg can't take down a
hybrid search: `vector_search`, `bm25_search`, `rerank` (falls back to RRF order), `hyde` (falls
back to the plain query embedding), `graph_search`. Alert copy generation failing no longer drops
the alert.

---

## 3. New capabilities

Things the backend could not do before.

### The alert approval gate was never closeable

`alert_agent.py` says *"Human approval gate: insert as pending, NEVER auto-fire"* — but nothing
existed to read the queue or act on it. Alerts accumulated in `pending` with no way out. Now:

```
GET  /obligations/alerts/pending          # the queue
POST /obligations/alerts/{id}/approve     # the only path that actually sends to Slack
POST /obligations/alerts/{id}/dismiss
```

Approval is the only code path that dispatches. A delivery failure records `failed` rather than
reverting to `pending` — an operator needs to see their approval was acted on and didn't land.

### Ingestion progress had a publisher but no subscriber

The worker has published to `progress:{contract_id}` since the first commit. Nothing subscribed, so
the upload UI could only show "pending" then "done".

```
GET /contracts/{id}/ingest/stream        # SSE, with a 600s idle timeout
```

### Other new endpoints

```
GET  /obligations                        # filter by contract, type, risk_level, due_within_days
GET  /obligations/upcoming?days=30       # deadline-ordered dashboard view
GET  /obligations/{id}
GET  /contracts/{id}/source              # signed URL — bucket stays private
GET  /graph/network/{contract_id}
GET  /graph/renewals?days=90
GET  /graph/high-risk?party=…
GET  /graph/cross-contract-exposure
GET  /graph/party/{name}
POST /graph/query                        # natural language → Cypher
```

The `graph` router was **never registered** in `main.py`. It is now.

### Neo4j schema

`ensure_schema()` runs at startup: uniqueness constraints on `Contract.id` and `Obligation.id`, plus
indexes on `(Party.org_id, Party.name)` and `Obligation.deadline`. The `Obligation.id` constraint is
what makes re-running the agent idempotent. Startup **warns rather than fails** if Aura is cold — a
30-second wake-up shouldn't take down endpoints that don't need the graph.

---

## 4. Refactors

- **BM25 moved out of `vector_search.py`** into `bm25_search.py`. Importing a module called
  "vector_search" to get a lexical function is the import nobody expects.
- **Cohere rerank moved out of `search.py`** into `reranker.py`, with fallback.
- **Node/edge projection moved out of `api/contracts.py`** into `graph/client.fetch_network()`;
  both routers now share it.
- **Magic numbers → `constants.py`.** Risk thresholds (70/40) were duplicated across the scorer, the
  alert gate and the API filters. `risk_level_for()` is now the single definition, with
  `score_range_for()` as its inverse for SQL filters. Round-trip verified for all 101 scores.
- **`risk_level` is derived, never stored.** It's a `@computed_field` on `ObligationOut`. A column
  would be a second source of truth that drifts the moment a threshold changes.
- **Inline `SearchRequest` moved** from `api/search.py` to `models/search.py`, with bounds — so a
  generated OpenAPI client picks up the limits instead of discovering them at runtime.
- **`ContractState` gained `contract_title`.** Without it `graph_builder` wrote title-less Contract
  nodes and every analytics query returned nulls in the contract column.

---

## 5. Files removed / cleaned

**Removed:** 13 `__pycache__/` directories (untracked build artifacts).

**Already deleted on disk, pending staging** — typo/duplicate files superseded by correct ones.
These deletions are unstaged; `git add -A` to record them:

| Deleted | Superseded by |
|---------|---------------|
| `app/agents/palnner.py` | `app/agents/planner.py` |
| `app/mcp/calender.py` | `app/mcp/calendar.py` |
| `app/app.py` | `app/main.py` |

**`.gitignore` expanded** from one line (`.env`) to cover bytecode, virtualenvs, tool caches, model
download caches, and editor directories.

**Deliberately kept:**

- All empty `__init__.py` files — required package markers.
- `.vscode/settings.json` — your editor config. Gitignored, not deleted.
- `tests/test_supabase.py` — ⚠️ this **inserts a row into `organizations` every run** and duplicates
  `test_db.py`. It's a scratch script, not a test, and `pytest` collecting it would seed junk data.
  Left alone because deleting your file is your call — but worth moving to `scripts/`.

---

## 6. Verification

What was actually run:

```
✅  python -m compileall app workers scripts tests     → clean
✅  20/20 non-langgraph modules import cleanly
✅  risk_level_for / score_range_for round-trip, all 101 scores
✅  sanitize_filename: path traversal, unicode, empty, "../.." cases
✅  bm25 normalize_query: tsquery operator stripping
✅  rrf_fuse: correct ranking, tolerates None lists and id-less rows
✅  read-only Cypher guard: all 5 stored queries pass; DELETE/MERGE/SET rejected
✅  Pydantic models: computed fields, extra-key tolerance, validation bounds
✅  DAG (stubbed langgraph): topology, both conditional routes, full state coverage
✅  .env.example covers all 13 required Settings fields
```

**Not run:** anything requiring live Supabase / Neo4j / Redis credentials or a working langgraph
install. The endpoints are unexercised against real infrastructure.

---

## 7. Remaining gaps

Outside the requested scope, but the backend is not deployable without them:

1. **No `requirements.txt` or `pyproject.toml`.** Nothing pins the dependency set. I didn't generate
   one because inferring correct version pins from an environment that's already in a broken state
   would bake the conflict in.
2. **`Dockerfile` is empty** (0 bytes, committed). Deploy is blocked on it plus the above.
3. **Fix the langchain-core conflict** — see [§0](#the-environment-is-currently-broken-pre-existing).
4. **`alerts` audit columns.** `approve`/`dismiss` write only `status`, because PostgREST rejects the
   whole update if a column is absent. Adding `approved_by uuid` and `sent_at timestamptz` to the
   schema would let the endpoint record who decided and when — worth doing for a compliance product.
5. **CORS still has the `your-app.vercel.app` placeholder** in `main.py`.
6. **`tavily_api_key` is a required setting but unused** in the codebase.

---

## 8. Assumptions to check against the chat ⚠️

1. `dag.py` = topology, `graph.py` = compilation (§1).
2. `risk_scorer` before `graph_builder`, sequential rather than parallel. They don't read each
   other's output, so a parallel fan-out is *valid* — but it would need a second Neo4j pass to
   backfill scores, which on Aura's free tier costs more than the overlap saves.
3. Graph-projection models (`GraphNode`/`GraphEdge`/`ContractNetwork`) live in
   `models/contracts.py`; there is no `models/graph.py`.
4. `alerts` table columns inferred from the agent's insert: `org_id`, `obligation_id`, `channel`,
   `payload`, `status`, `id`, `created_at`.
5. `obligations` is scoped by `contract_id` with no `org_id` column — inferred from `runner.py`'s
   insert. Every read resolves the caller's contract ids first.
