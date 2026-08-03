"""Contract upload, listing and detail.

Upload returns as soon as the file is durably stored — parsing, chunking and
embedding all happen on a Celery worker. The client follows progress on the
SSE stream rather than holding a request open for the minutes marker-pdf
takes on a long agreement.
"""

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.core.auth import AuthContext, get_auth
from app.core.constants import ContractStatus
from app.db.celery_app import celery_app
from app.db.supabase import get_supabase
from app.graph import queries
from app.graph.client import fetch_network
from app.ingestion import storage
from app.models.contracts import (
    ContractDetail,
    ContractNetwork,
    ContractSummary,
    UploadResponse,
)

router = APIRouter()


@router.post("/upload", response_model=UploadResponse)
async def upload_contract(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth),
):
    contents = await file.read()

    # Validation lives in the storage module so any future re-ingest path
    # enforces exactly the same type and size limits.
    try:
        storage.validate_upload(file.content_type, len(contents))
    except storage.UnsupportedFileTypeError as e:
        raise HTTPException(415, str(e))
    except storage.FileTooLargeError as e:
        raise HTTPException(413, str(e))

    contract_id = str(uuid.uuid4())
    # build_path sanitises the filename. It previously went into the object
    # key raw, so an upload named "../../other-org/x.pdf" wrote outside its
    # own org prefix — which is exactly what storage RLS keys off.
    storage_path = storage.build_path(auth.org_id, contract_id, file.filename)
    storage.upload(storage_path, contents, file.content_type)

    sb = get_supabase()
    sb.table("contracts").insert({
        "id": contract_id,
        "org_id": auth.org_id,
        "title": file.filename,
        "file_path": storage_path,
        "status": ContractStatus.PENDING.value,
        "metadata": {"file_size": len(contents)},
    }).execute()

    # Returns instantly; the worker picks the job up off the Redis broker.
    celery_app.send_task(
        "workers.tasks.ingest_contract",
        args=[contract_id, auth.org_id, storage_path],
    )
    return UploadResponse(contract_id=contract_id)


@router.get("", response_model=list[ContractSummary])
async def list_contracts(auth: AuthContext = Depends(get_auth)):
    res = (
        get_supabase().table("contracts")
        .select("id,title,status,metadata,created_at")
        .eq("org_id", auth.org_id)
        .order("created_at", desc=True)
        .execute()
    )
    return res.data or []


@router.get("/{contract_id}", response_model=ContractDetail)
async def get_contract(contract_id: str, auth: AuthContext = Depends(get_auth)):
    sb = get_supabase()
    # `.limit(1)` rather than `.single()`: single() raises a PostgREST error
    # when there are no rows, which surfaced as a 500 for what is plainly a
    # 404 — including for any id belonging to another org.
    res = (
        sb.table("contracts").select("*")
        .eq("id", contract_id).eq("org_id", auth.org_id)
        .limit(1).execute()
    )
    if not res.data:
        raise HTTPException(404, "Contract not found")

    obligations = (
        sb.table("obligations").select("*")
        .eq("contract_id", contract_id)
        .order("risk_score", desc=True)
        .execute()
    )
    return {**res.data[0], "obligations": obligations.data or []}


@router.get("/{contract_id}/source")
async def contract_source_url(contract_id: str, auth: AuthContext = Depends(get_auth)):
    """Short-lived signed URL for the original PDF, so the viewer can show
    the source next to an extracted clause without the bucket being public."""
    res = (
        get_supabase().table("contracts").select("file_path")
        .eq("id", contract_id).eq("org_id", auth.org_id)
        .limit(1).execute()
    )
    if not res.data:
        raise HTTPException(404, "Contract not found")
    url = storage.signed_url(res.data[0]["file_path"])
    if not url:
        raise HTTPException(502, "Could not sign the storage object")
    return {"url": url}


@router.get("/{contract_id}/network", response_model=ContractNetwork)
async def contract_network(contract_id: str, auth: AuthContext = Depends(get_auth)):
    """Alias of `GET /graph/network/{id}` — the frontend already calls it
    here. The node/edge projection itself lives in `app.graph.client` rather
    than being written out inline in two routers.

    The ownership check is not optional: Neo4j Contract nodes carry no
    org_id, so without it any authenticated caller could read any org's
    contract graph by id. The original version had no check at all.
    """
    owned = (
        get_supabase().table("contracts").select("id")
        .eq("id", contract_id).eq("org_id", auth.org_id)
        .limit(1).execute()
    )
    if not owned.data:
        raise HTTPException(404, "Contract not found")
    return await fetch_network(queries.GET_CONTRACT_NETWORK, contract_id=contract_id)
