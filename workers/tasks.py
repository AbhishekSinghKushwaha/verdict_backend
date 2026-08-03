"""Asynchronous ingestion pipeline.

Runs out-of-process because `marker_single` loads several hundred MB of
vision models and a 50-page contract takes minutes. The upload endpoint
returns the instant the file is in storage; everything below happens on a
Celery worker and reports progress over Redis pub/sub.
"""

from app.core.constants import CLAUSE_INSERT_BATCH_SIZE, ContractStatus
from app.db.celery_app import celery_app
from app.db.redis import publish_progress
from app.db.supabase import get_supabase
from app.ingestion.chunker import chunk_document
from app.ingestion.embedder import embed_chunks
from app.ingestion.parser import parse_pdf
from app.ingestion.storage import download


def _set_status(contract_id: str, status: ContractStatus, error: str | None = None):
    """Write the status to Postgres and mirror it onto the progress channel.

    Progress publishing goes through `app.db.redis`, which holds one pooled
    connection per worker process. This used to open a brand-new Redis
    connection on every call — several per ingestion, none of them closed,
    against an Upstash tier that counts connections.
    """
    update = {"status": status.value, "updated_at": "now()"}
    if error:
        update["error_message"] = error
    get_supabase().table("contracts").update(update).eq("id", contract_id).execute()
    publish_progress(contract_id, status.value, error or "")


@celery_app.task(name="workers.tasks.ingest_contract", bind=True, max_retries=1)
def ingest_contract(self, contract_id: str, org_id: str, storage_path: str):
    sb = get_supabase()
    try:
        _set_status(contract_id, ContractStatus.PARSING)
        file_bytes = download(storage_path)
        parsed = parse_pdf(file_bytes, storage_path.split("/")[-1])

        chunks = chunk_document(parsed["text"])
        if not chunks:
            # Almost always a scanned PDF with no text layer. Failing here
            # with a readable reason beats indexing zero clauses and letting
            # the user discover it as an empty analysis run.
            _set_status(
                contract_id,
                ContractStatus.FAILED,
                "No extractable clauses — the PDF may be a scan without a text layer",
            )
            return {"contract_id": contract_id, "clauses": 0}

        _set_status(contract_id, ContractStatus.EMBEDDING)
        embedded = embed_chunks(chunks)

        rows = [
            {
                "contract_id": contract_id,
                "clause_type": c["clause_type"],
                "text": c["text"],
                "page_num": c["page_estimate"],
                "embedding": c["embedding"],
            }
            for c in embedded
        ]

        # Re-ingesting a contract would otherwise stack a second copy of every
        # clause behind the first, doubling every retrieval hit for it.
        sb.table("clauses").delete().eq("contract_id", contract_id).execute()

        # Batched insert: a 384-float vector per row makes a single statement
        # for a long contract large enough to be rejected outright.
        for i in range(0, len(rows), CLAUSE_INSERT_BATCH_SIZE):
            sb.table("clauses").insert(rows[i : i + CLAUSE_INSERT_BATCH_SIZE]).execute()

        sb.table("contracts").update({
            "metadata": {**parsed["metadata"], "clause_count": len(rows)}
        }).eq("id", contract_id).execute()

        _set_status(contract_id, ContractStatus.INDEXED)
        return {"contract_id": contract_id, "clauses": len(rows)}

    except Exception as e:
        _set_status(contract_id, ContractStatus.FAILED, str(e))
        raise
