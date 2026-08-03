"""Vocabularies and tuning constants shared across ingestion, agents, RAG
and the API layer.

Anything a model is instructed to emit, a database column constrains, or a
retrieval stage tunes lives here exactly once. Duplicating these inside
prompt strings is how the extractor and the database silently drift apart.

Enums subclass ``str`` so they compare equal to the plain strings that come
back from Supabase and Neo4j, and serialise without a custom encoder.
"""

from enum import Enum


# --------------------------------------------------------------------------
# Document vocabulary
# --------------------------------------------------------------------------

class ClauseType(str, Enum):
    """Output of `app.ingestion.chunker.detect_clause_type`."""
    PAYMENT = "payment"
    RENEWAL = "renewal"
    TERMINATION = "termination"
    INDEMNIFICATION = "indemnification"
    CONFIDENTIALITY = "confidentiality"
    GOVERNING_LAW = "governing_law"
    GENERAL = "general"


class ObligationType(str, Enum):
    """The `type` field the extractor is told to emit. Kept separate from
    ClauseType: a payment clause can yield a renewal obligation."""
    PAYMENT = "payment"
    RENEWAL = "renewal"
    TERMINATION = "termination"
    INDEMNIFICATION = "indemnification"
    CONFIDENTIALITY = "confidentiality"
    OTHER = "other"


class Frequency(str, Enum):
    ONE_TIME = "one-time"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUALLY = "annually"


# Ordered by business risk. The planner falls back to this when the LLM
# returns an unusable task_order.
PRIORITY_CLAUSE_ORDER: tuple[str, ...] = (
    ClauseType.RENEWAL,
    ClauseType.PAYMENT,
    ClauseType.TERMINATION,
    ClauseType.INDEMNIFICATION,
    ClauseType.CONFIDENTIALITY,
    ClauseType.GOVERNING_LAW,
)

# Clause types the planner never ranked get sorted last.
UNRANKED_CLAUSE_RANK = 99

DEFAULT_CURRENCY = "USD"
UNKNOWN_PARTY = "Unknown"


# --------------------------------------------------------------------------
# Lifecycle states
# --------------------------------------------------------------------------

class ContractStatus(str, Enum):
    """Written to `contracts.status` and published on the progress channel."""
    PENDING = "pending"
    PARSING = "parsing"
    EMBEDDING = "embedding"
    INDEXED = "indexed"
    FAILED = "failed"


TERMINAL_CONTRACT_STATUSES = (ContractStatus.INDEXED, ContractStatus.FAILED)


class AlertStatus(str, Enum):
    """Alerts are queued as PENDING and only leave that state through an
    explicit human decision — see `app.api.obligations`."""
    PENDING = "pending"
    APPROVED = "approved"
    SENT = "sent"
    DISMISSED = "dismissed"
    FAILED = "failed"


class AlertChannel(str, Enum):
    SLACK = "slack"
    CALENDAR = "calendar"


# --------------------------------------------------------------------------
# Risk scoring
# --------------------------------------------------------------------------

class RiskLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


RISK_SCORE_MIN = 0
RISK_SCORE_MAX = 100
RISK_HIGH_THRESHOLD = 70
RISK_MEDIUM_THRESHOLD = 40

# What an obligation scores when the scorer call fails outright. Medium, so
# it neither drowns the dashboard nor silently disappears from alerts.
RISK_SCORE_ON_FAILURE = 50
RISK_REASON_ON_FAILURE = "Scoring failed, defaulted to medium"


def clamp_risk_score(score: int) -> int:
    return max(RISK_SCORE_MIN, min(RISK_SCORE_MAX, int(score)))


def risk_level_for(score: int) -> RiskLevel:
    """Single definition of the band boundaries. The API filters, the alert
    gate and the scorer each used to carry their own copy of these numbers."""
    if score >= RISK_HIGH_THRESHOLD:
        return RiskLevel.HIGH
    if score >= RISK_MEDIUM_THRESHOLD:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def score_range_for(level: RiskLevel) -> tuple[int, int]:
    """Inverse of `risk_level_for`, for SQL range filters. The obligations
    table stores `risk_score`, not the derived level, so filtering by level
    means filtering by range."""
    if level == RiskLevel.HIGH:
        return RISK_HIGH_THRESHOLD, RISK_SCORE_MAX
    if level == RiskLevel.MEDIUM:
        return RISK_MEDIUM_THRESHOLD, RISK_HIGH_THRESHOLD - 1
    return RISK_SCORE_MIN, RISK_MEDIUM_THRESHOLD - 1


# --------------------------------------------------------------------------
# Agent pipeline
# --------------------------------------------------------------------------

# Only obligations falling due inside this window are worth alerting on.
ALERT_HORIZON_DAYS = 90

# Default lookahead for the "what auto-renews soon?" graph query.
RENEWAL_LOOKAHEAD_DAYS = 90

EXTRACTOR_BATCH_SIZE = 3        # clauses per LLM call
EXTRACTOR_MAX_CONCURRENT = 2    # stay well under NVIDIA free tier's ~40 RPM
SCORER_MAX_CONCURRENT = 2       # Nemotron 3 Ultra is the priciest call

# Node names — referenced by the DAG, the checkpointer and the trace UI.
NODE_PLANNER = "planner"
NODE_EXTRACTOR = "extractor"
NODE_RISK_SCORER = "risk_scorer"
NODE_GRAPH_BUILDER = "graph_builder"
NODE_ALERT_AGENT = "alert_agent"


# --------------------------------------------------------------------------
# Ingestion
# --------------------------------------------------------------------------

STORAGE_BUCKET = "contracts"

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384
EMBEDDING_BATCH_SIZE = 32

# BGE is trained with asymmetric prefixes: documents and queries are encoded
# under different instructions. Using one prefix for both degrades recall.
BGE_DOC_PREFIX = "Represent this legal clause for retrieval: "
BGE_QUERY_PREFIX = "Represent this question for retrieving legal clauses: "

MAX_CHUNK_TOKENS = 512
TOKEN_ESTIMATE_RATIO = 4        # ~4 chars per token for English legal text
CHARS_PER_PAGE = 3000           # rough page estimate for citation anchors
MIN_GENERAL_PARAGRAPH_CHARS = 100

PARSER_TIMEOUT_SECONDS = 300
CLAUSE_INSERT_BATCH_SIZE = 100


# --------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------

RRF_K = 60                      # Cormack et al.'s original constant
VECTOR_TOP_K = 20
BM25_TOP_K = 20
FUSION_TOP_N = 20
RERANK_TOP_N = 5
RERANK_MODEL = "rerank-english-v3.0"
HYDE_CLAUSE_COUNT = 3
HYDE_MIN_CLAUSE_CHARS = 30

RPC_VECTOR_SEARCH = "search_clauses_vector"
RPC_BM25_SEARCH = "search_clauses_bm25"

GRAPH_QUERY_LIMIT = 20

# Defense in depth for the NL->Cypher path. The prompt says read-only; this
# is what actually enforces it before anything reaches the driver.
CYPHER_WRITE_KEYWORDS = (
    "create", "merge", "delete", "detach", "set ",
    "remove", "drop", "load csv", "call db.", "call apoc",
)


# --------------------------------------------------------------------------
# Redis channels
# --------------------------------------------------------------------------

PROGRESS_CHANNEL_PREFIX = "progress"


def progress_channel(contract_id: str) -> str:
    """The pub/sub channel the ingestion worker writes to and the SSE
    endpoint subscribes to."""
    return f"{PROGRESS_CHANNEL_PREFIX}:{contract_id}"
