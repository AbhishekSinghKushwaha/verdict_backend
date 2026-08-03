"""Supabase Storage access for contract source files.

Object keys are `{org_id}/{contract_id}/{filename}`. The org prefix is what
storage RLS policies match on, so it is not cosmetic — get the layout wrong
and cross-tenant reads become possible.

Upload and download were previously inlined in the API handler and the Celery
task respectively, each with its own literal bucket name and its own idea of
how to build a path. One of them did not sanitise the filename.
"""

import re
import unicodedata
from pathlib import PurePosixPath

from app.core.config import get_settings
from app.core.constants import STORAGE_BUCKET
from app.db.supabase import get_supabase

# Supabase object keys tolerate a narrow character set; anything else risks a
# rejected upload or a key that cannot be signed later.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_FILENAME_LEN = 120


class FileTooLargeError(ValueError):
    pass


class UnsupportedFileTypeError(ValueError):
    pass


def sanitize_filename(filename: str) -> str:
    """Reduce a user-supplied filename to a safe object-key segment.

    `PurePosixPath(...).name` is the important part: it strips any directory
    component, so an upload named `../../other-org/evil.pdf` cannot escape
    its own prefix.
    """
    name = PurePosixPath(filename or "").name or "document.pdf"
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = _UNSAFE.sub("_", name).strip("._") or "document.pdf"
    if len(name) > _MAX_FILENAME_LEN:
        stem, _, ext = name.rpartition(".")
        name = f"{stem[: _MAX_FILENAME_LEN - len(ext) - 1]}.{ext}" if ext else name[:_MAX_FILENAME_LEN]
    return name


def build_path(org_id: str, contract_id: str, filename: str) -> str:
    return f"{org_id}/{contract_id}/{sanitize_filename(filename)}"


def validate_upload(content_type: str | None, size_bytes: int) -> None:
    """Both checks in one place so the limits cannot disagree between the
    upload endpoint and any future re-ingest path."""
    settings = get_settings()
    if content_type not in settings.supported_types:
        raise UnsupportedFileTypeError(f"Unsupported type: {content_type}")
    limit = settings.max_file_size_mb * 1024 * 1024
    if size_bytes > limit:
        raise FileTooLargeError(f"File exceeds {settings.max_file_size_mb}MB limit")


def upload(path: str, data: bytes, content_type: str = "application/pdf") -> str:
    """Store the raw file and return its object key.

    `upsert` is on so that retrying a failed ingestion with the same contract
    id overwrites rather than erroring with "resource already exists".
    """
    get_supabase().storage.from_(STORAGE_BUCKET).upload(
        path,
        data,
        {"content-type": content_type, "upsert": "true"},
    )
    return path


def download(path: str) -> bytes:
    """Fetch the raw bytes back. Called by the ingestion worker."""
    return get_supabase().storage.from_(STORAGE_BUCKET).download(path)


def signed_url(path: str, expires_in: int = 3600) -> str | None:
    """Time-limited read URL, so the frontend can render the source PDF
    without the bucket ever being public."""
    res = get_supabase().storage.from_(STORAGE_BUCKET).create_signed_url(path, expires_in)
    if not isinstance(res, dict):
        return None
    # supabase-py has used both spellings across releases.
    return res.get("signedURL") or res.get("signedUrl") or res.get("signed_url")


def delete(path: str) -> None:
    get_supabase().storage.from_(STORAGE_BUCKET).remove([path])
