"""Celery worker entrypoint.

    celery -A workers.celery_app worker --loglevel=info --pool=solo

The configured app lives in `app.db.celery_app` because the FastAPI process
imports it too — it calls `send_task` from the upload handler and must talk
to the same broker with the same serialisers. This module exists so the
worker command line has a home under `workers/`, next to the tasks it runs,
without a second Celery configuration drifting out of sync with the first.

Importing `workers.tasks` here is what registers the task implementations.
The `include=` setting on the app covers `celery` invocations, but not a
programmatic import of this module, so it is done explicitly.
"""

from app.db.celery_app import celery_app
from workers import tasks  # noqa: F401  — import registers @celery_app.task

# `celery -A workers.celery_app` looks for an attribute named `app`, `celery`
# or `celery_app`; all three are provided so any invocation style works.
app = celery_app
celery = celery_app

__all__ = ["celery_app", "app", "celery"]
